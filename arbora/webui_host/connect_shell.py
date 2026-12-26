"""The page on which a person connects an account, in front of the web interface (R059.2).

It is two empty documents and one script file, and it needs nothing of the interface behind
it. Nobody has to be signed in to load them, because they hold no data: the script asks
arbora as the person, and arbora judges each request (``arbora.api.http.connect_page``). The
answer of the provider leaves the address of the browser before anything else happens.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

__all__ = ["CONNECT_PATHS", "ConnectShell"]

_SCRIPT_PATH = "/auth/connect/page.js"
_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Connect an account - Arbora</title>
</head>
<body>
<main>
<h1>Connect an account</h1>
<p id="said" role="status">One moment.</p>
<p><button id="connect" type="button" hidden>Connect</button>
<button id="go" type="button" hidden>Go there</button>
<button id="end" type="button" hidden>Disconnect</button></p>
<noscript><p>This page needs JavaScript to connect the account. Allow it for this address
and load the page again. Nothing was connected.</p></noscript>
</main>
<script src="/auth/connect/page.js"></script>
</body>
</html>
"""
_SCRIPT = """'use strict'
;(() => {
  const KEY = 'arbora-page-session'
  const byId = (id) => document.getElementById(id)
  const query = new URLSearchParams(location.search)
  let code = /^#code=([A-Za-z0-9_-]{16,512})$/.exec(location.hash)
  const back = /^\\/auth\\/connect\\/callback\\/([0-9a-f]{64})$/.exec(location.pathname)
  // The answer of the provider and the one-time code stay in no history.
  history.replaceState(null, '', back ? location.pathname : location.pathname + location.search)

  const say = (text) => { byId('said').textContent = text }
  const allows = (told) => !told.allows.length ? ' The provider did not say what it allows.'
    : ' The provider allows: ' + told.allows.join(', ')
      + (told.allows_more ? ' and ' + told.allows_more + ' more.' : '.')
  const show = (id, act) => { byId(id).hidden = !act; byId(id).onclick = act }
  const post = (path, body, headers) => fetch(path, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', ...headers },
    body: JSON.stringify(body),
  })

  async function localSession() {
    if (code) {
      const answer = await post('/local/session', { code: code[1] }, {})
      code = null // It works once.
      const session = answer.ok ? (await answer.json()).session : ''
      if (session) sessionStorage.setItem(KEY, session)
    }
    return sessionStorage.getItem(KEY)
  }

  async function proof() {
    const session = await localSession()
    if (session) return { 'X-Arbora-Page-Session': session }
    const answer = await fetch('/auth/session', { credentials: 'same-origin', cache: 'no-store' })
    const who = answer.ok ? await answer.json() : {}
    return who.csrf_token ? { 'X-CSRF-Token': who.csrf_token } : {}
  }

  async function ask(act, body) {
    const answer = await post('/api/v1/console/connect/' + act, body, await proof())
    const told = await answer.json().catch(() => ({}))
    if (answer.ok && told.ok) return told.result
    if (answer.status === 401) {
      throw new Error('Arbora does not know who you are here. Sign in to arbora in this '
        + 'browser, or run "arbora open" on this computer, and open this page again.')
    }
    throw new Error((told.error && told.error.message) || 'Arbora can not answer now. Try again.')
  }

  const tried = (work) => async () => {
    for (const id of ['connect', 'go', 'end']) show(id, null)
    try { await work() } catch (fault) { say(fault.message) }
  }

  const finish = tried(async () => {
    const sent = { way: back[1] }
    for (const name of ['state', 'code', 'error', 'iss']) {
      if (query.has(name)) sent[name] = query.get(name)
    }
    const done = await ask('finish', sent)
    say('Your account at ' + done.server + ' is connected. You can close this window.'
      + allows(done))
  })

  const server = query.get('server') || ''
  const connect = tried(async () => {
    say('One moment.')
    const address = new URL((await ask('begin', { server })).address)
    // Its page can look like this one, so the person reads whose it is before they leave.
    say('The page that comes next belongs to ' + address.host + ' and not to arbora, '
      + 'whatever it looks like. It asks you to sign in there and to allow the access. '
      + 'Check this name in the address bar.')
    show('go', () => location.assign(address.href))
  })
  const end = tried(async () => {
    const done = await ask('end', { server })
    say('Your account at ' + server + ' is disconnected' + (done.provider_told
      ? '.' : ' here. The provider was not told; end the access there too.')
      + (done.removed ? '' : ' The old versions of the token could not be removed from the '
        + 'secret store; whoever runs arbora has to delete them there.'))
    show('connect', connect)
  })
  const start = tried(async () => {
    const told = await ask('state', { server })
    const state = told.state
    const connected = state === 'connected' || state === 'renewing'
    say(connected
      ? 'Your account at ' + server + ' is connected.' + allows(told)
      : 'Arbora uses ' + server + ' with your own account there. The provider asks you first.')
    show(connected ? 'end' : 'connect', connected ? end : connect)
  })

  if (!back) start()
  else if (query.has('state')) finish()
  // The answer is gone from the address, so this is the page loaded once more.
  else say('This page has done its work, and loading it again changes nothing. '
    + 'You can close this window.')
})()
"""
_FILES: Mapping[str, tuple[str, bytes]] = MappingProxyType(
    {
        "/auth/connect": ("text/html; charset=utf-8", _PAGE.encode()),
        _SCRIPT_PATH: ("text/javascript; charset=utf-8", _SCRIPT.encode()),
    }
)
CONNECT_PATHS = frozenset(_FILES)
#: Each provider sends the browser back to its own address.
_WAY_BACK = re.compile(r"/auth/connect/callback/[0-9a-f]{64}")
_POLICY = (
    "default-src 'none'; script-src 'self'; connect-src 'self'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)
_HEADERS = (
    (b"content-security-policy", _POLICY.encode()),
    (b"cache-control", b"no-store"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-content-type-options", b"nosniff"),
)


def _file_at(path: str) -> tuple[str, bytes] | None:
    return _FILES["/auth/connect"] if _WAY_BACK.fullmatch(path) else _FILES.get(path)


class ConnectShell:
    """``app`` with the page in front of it."""

    def __init__(self, app: Any) -> None:
        self._app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        reads = scope["type"] == "http" and scope.get("method") in {"GET", "HEAD"}
        found = _file_at(str(scope.get("path", ""))) if reads else None
        if found is None:
            await self._app(scope, receive, send)
            return
        kind, body = found
        headers = [
            (b"content-type", kind.encode()),
            (b"content-length", str(len(body)).encode()),
            *_HEADERS,
        ]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        sent = b"" if scope["method"] == "HEAD" else body
        await send({"type": "http.response.body", "body": sent})
