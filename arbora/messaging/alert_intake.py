"""Arbora HTTP alert intake for governed messaging delivery.

Lets external monitoring — uptime-kuma, Alertmanager, any webhook source — route
notifications THROUGH meristem messaging instead of each tool configuring its own
Telegram/Mattermost notifier. POST a webhook here and it is delivered on the configured
default platform/channel via the SAME connected backend the daemon already runs, so alerts
inherit the one unified messaging stack (Universal-capability: built once in messaging, every
producer reuses it).

Opt-in + non-fatal: only started when ``MESSAGING_ALERT_INTAKE_PORT`` is set, and a failure
here never touches the inbound listeners (it runs as an independent task).

Payload shapes handled: a bare string, ``{"text"|"msg"|"message"|"content": ...}`` (uptime-kuma
sends ``msg``), and Alertmanager ``{"alerts": [...]}``.
"""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import logging
from typing import Any

from aiohttp import web

from arbora.core.environment import read_env
from arbora.messaging.transport import resolve_secret

logger = logging.getLogger(__name__)

_MAX_BODY_BYTES = 256 * 1024
_MAX_ALERT_CHARS = 4_000
_MAX_ALERTS = 100
_DELIVERY_TIMEOUT_SECONDS = 30
_MAX_CONCURRENT_DELIVERIES = 16


def _extract_scalar_text(body: dict[str, Any]) -> str | None:
    for key in ("text", "msg", "message", "content"):
        if body.get(key):
            return str(body[key])[:_MAX_ALERT_CHARS]
    return None


def _format_alert(alert: Any) -> str | None:
    if not isinstance(alert, dict):
        return None
    annotations = alert.get("annotations", {}) or {}
    labels = alert.get("labels", {}) or {}
    if not isinstance(annotations, dict):
        annotations = {}
    if not isinstance(labels, dict):
        labels = {}
    return f"[{alert.get('status', '?')}] " + (
        annotations.get("summary")
        or annotations.get("description")
        or labels.get("alertname", "alert")
    )


def _extract_alerts_text(body: dict[str, Any]) -> str | None:
    alerts = body.get("alerts")
    if not isinstance(alerts, list):
        return None
    lines = []
    for alert in alerts[:_MAX_ALERTS]:
        line = _format_alert(alert)
        if line is not None:
            lines.append(line)
    if lines:
        return "\n".join(lines)[:_MAX_ALERT_CHARS]
    return None


def extract_alert_text(body: Any) -> str:
    """Pull a human-readable message out of a webhook payload."""
    if isinstance(body, str):
        return (body.strip() or "(empty alert)")[:_MAX_ALERT_CHARS]
    if isinstance(body, dict):
        text = _extract_scalar_text(body)
        if text is not None:
            return text
        text = _extract_alerts_text(body)
        if text is not None:
            return text
    return json.dumps(body, ensure_ascii=False, default=str)[:_MAX_ALERT_CHARS]


def _loopback_bind(host: str) -> bool:
    value = str(host or "").strip().lower()
    if value in {"localhost", "localhost."}:
        return True
    try:
        return ipaddress.ip_address(value.strip("[]").split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _bearer_token(request: web.Request) -> str:
    scheme, separator, credential = request.headers.get("Authorization", "").partition(
        " "
    )
    if separator and scheme.lower() == "bearer":
        return credential.strip()
    return ""


def _resolve_alert_intake_token() -> str | None:
    """Resolve the configured bearer token without exposing reference details."""
    token_ref = str(read_env("MESSAGING_ALERT_INTAKE_TOKEN_REF", "") or "").strip()
    if not token_ref:
        logger.error("messaging alert-intake disabled: token reference is required")
        return None
    token = resolve_secret(token_ref)
    if not token:
        logger.error("messaging alert-intake disabled: token reference is unresolved")
        return None
    return str(token)


def alert_events(body: Any) -> list[dict[str, str]]:
    """The observable alerts of a payload: state, severity, name and source label.

    An Alertmanager payload yields one entry per alert with ``firing`` or
    ``resolved`` from its status; any other payload is one plain ``firing`` alert.
    """
    alerts = body.get("alerts") if isinstance(body, dict) else None
    if not isinstance(alerts, list):
        return [
            {"state": "firing", "severity": "warning", "name": "alert", "source": ""}
        ]
    found: list[dict[str, str]] = []
    for alert in alerts[:_MAX_ALERTS]:
        if not isinstance(alert, dict):
            continue
        labels = alert.get("labels")
        labels = labels if isinstance(labels, dict) else {}
        found.append(
            {
                "state": "resolved" if alert.get("status") == "resolved" else "firing",
                "severity": str(labels.get("severity") or "warning"),
                "name": str(labels.get("alertname") or "alert"),
                "source": str(labels.get("instance") or labels.get("service") or ""),
            }
        )
    return found


def observe_alerts(body: Any) -> None:
    """Emit one ``alert`` event per accepted alert whose source connector has an owner."""
    from urllib.parse import quote

    from arbora.observer.connector_owners import owner_of
    from arbora.observer.emit import emit

    for alert in alert_events(body):
        tenant = owner_of(alert["source"]) if alert["source"] else None
        if tenant is None:
            continue
        emit(
            "alert",
            subject=f"urn:arbora:connector:{quote(alert['source'], safe='')}",
            state=alert["state"],
            attrs={"severity": alert["severity"], "name": alert["name"]},
            tenant=tenant,
        )


async def _handle(request: web.Request) -> web.Response:
    supplied = _bearer_token(request)
    required = request.app["alert_intake_token"]
    if not supplied or not hmac.compare_digest(supplied, required):
        return web.json_response(
            {"ok": False, "error": "authentication required"}, status=401
        )

    deliveries: asyncio.Semaphore = request.app["alert_intake_deliveries"]
    if deliveries.locked():
        return web.json_response(
            {"ok": False, "error": "delivery capacity exhausted"}, status=429
        )

    engine = request.app["engine"]
    async with deliveries:
        try:
            body: Any = await request.json()
        except ValueError:
            body = await request.text()
        text = extract_alert_text(body)
        observe_alerts(body)

        platform = read_env("MESSAGING_DEFAULT_PLATFORM")
        channel = read_env("MESSAGING_DEFAULT_CHANNEL")
        if not channel:
            return web.json_response(
                {"ok": False, "error": "alert destination is unavailable"}, status=503
            )

        from arbora.messaging.service import MessagingService

        svc = MessagingService.instance(engine)
        backend = await svc.get_backend(platform)
        if backend is None:
            return web.json_response(
                {"ok": False, "error": "alert destination is unavailable"}, status=503
            )
        try:
            await asyncio.wait_for(
                backend.send_message(channel, text),
                timeout=_DELIVERY_TIMEOUT_SECONDS,
            )
        except Exception as exc:  # boundary is fail-closed + generic
            logger.warning(
                "alert-intake delivery failed (%s)", type(exc).__name__, exc_info=True
            )
            return web.json_response(
                {"ok": False, "error": "alert delivery failed"}, status=502
            )
        return web.json_response({"ok": True})


async def serve_alert_intake(engine: Any, port: int) -> None:
    """Run the alert-intake HTTP server until cancelled. Never raises into the caller."""
    host = str(read_env("MESSAGING_ALERT_INTAKE_HOST") or "").strip()
    allow_remote = str(
        read_env("MESSAGING_ALERT_INTAKE_ALLOW_REMOTE", "False") or "False"
    ).lower() in {"1", "true", "yes", "on"}
    if not _loopback_bind(host) and not allow_remote:
        logger.error(
            "messaging alert-intake disabled: non-loopback bind is not approved"
        )
        return

    token = _resolve_alert_intake_token()
    if token is None:
        return

    app = web.Application(client_max_size=_MAX_BODY_BYTES)
    app["engine"] = engine
    app["alert_intake_token"] = token
    app["alert_intake_deliveries"] = asyncio.Semaphore(_MAX_CONCURRENT_DELIVERIES)

    async def _health(_request: web.Request) -> web.Response:
        return web.json_response({"ok": True})

    app.router.add_post("/alert", _handle)
    app.router.add_get("/health", _health)
    runner = web.AppRunner(app)
    try:
        await runner.setup()
        site = web.TCPSite(runner, host, port)
        await site.start()
        logger.info(
            "[CONCEPT:MERISTEM-ECO.messaging.alert-intake] messaging alert-intake enabled on port %s",
            port,
        )
        await asyncio.Event().wait()  # run until the task is cancelled
    except asyncio.CancelledError:
        raise
    except Exception:  # the intake is best-effort; never kill the daemon
        logger.exception("messaging alert-intake crashed (listeners keep running)")
    finally:
        with __import__("contextlib").suppress(Exception):
            await runner.cleanup()
