"""A browser as the web interface sees it, for tests over a running arbora."""

from __future__ import annotations

from typing import Any

import httpx


class Browser:
    """One browser behind the TLS endpoint the runbook asks for."""

    def __init__(self, port: int, origin: str) -> None:
        self._client = httpx.Client(
            base_url=f"http://127.0.0.1:{port}",
            headers={
                "Host": origin.removeprefix("https://"),
                "Origin": origin,
                "X-Forwarded-Proto": "https",
                "X-Forwarded-For": "127.0.0.1",
            },
            timeout=30,
        )
        self.cookies: dict[str, str] = {}

    def send(self, method: str, path: str, **more: Any) -> httpx.Response:
        held = "; ".join(f"{name}={value}" for name, value in self.cookies.items())
        headers = {"Cookie": held, **more.pop("headers", {})}
        answer = self._client.request(method, path, headers=headers, **more)
        for value in answer.headers.get_list("set-cookie"):
            name, _, held = value.split(";")[0].partition("=")
            self.cookies[name] = held
        return answer

    def session(self) -> dict[str, Any]:
        return dict(self.send("GET", "/auth/session").json())

    def ask(self, operation: str) -> int:
        """The status of one read a page makes with the session."""
        proof = {"X-CSRF-Token": str(self.session().get("csrf_token"))}
        path = f"/api/v1/ops/{operation}"
        return self.send("POST", path, json={}, headers=proof).status_code

    def sign_out(self) -> httpx.Response:
        proof = {"X-CSRF-Token": str(self.session()["csrf_token"])}
        return self.send("POST", "/auth/logout", headers=proof)
