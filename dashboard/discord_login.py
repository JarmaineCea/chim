"""Owner-only Discord sign-in. OAuth tokens never become ledger sessions."""
import asyncio
import re
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

import aiohttp
from aiohttp import web

CALLBACK = "/auth/discord/callback"
API = "https://discord.com/api/v10"
LIFETIME = 300


@dataclass(frozen=True)
class DiscordLogin:
    client_id: str
    secret: str = field(repr=False)
    owner_id: str

    @classmethod
    def from_env(cls, env):
        values = [(env.get("LEDGER_DISCORD_" + key) or "").strip()
                  for key in ("CLIENT_ID", "CLIENT_SECRET", "OWNER_ID")]
        if not any(values):
            return None
        client, secret, owner = values
        if not secret or not all(re.fullmatch(r"[1-9][0-9]{15,19}", v) for v in (client, owner)):
            raise ValueError("Set LEDGER_DISCORD_CLIENT_ID, LEDGER_DISCORD_CLIENT_SECRET "
                             "and LEDGER_DISCORD_OWNER_ID together.")
        return cls(client, secret, owner)

    async def identity(self, code, redirect):
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as client:
            async with client.post(API + "/oauth2/token", allow_redirects=False,
                                   auth=aiohttp.BasicAuth(self.client_id, self.secret),
                                   data={"grant_type": "authorization_code", "code": code,
                                         "redirect_uri": redirect}) as response:
                if response.status != 200:
                    return None
                token = (await response.json())["access_token"]
            async with client.get(API + "/users/@me", allow_redirects=False,
                                  headers={"Authorization": "Bearer " + token}) as response:
                if response.status == 200:
                    return (await response.json())["id"]
        return None

    def install(self, app, origin, cookie, secure, login_page, issue_session):
        pending = {}
        redirect = origin + CALLBACK
        state_cookie = cookie + "-state"

        async def start(request):
            now = time.monotonic()
            while pending and (len(pending) >= 256 or pending[next(iter(pending))][1] <= now):
                pending.pop(next(iter(pending)))
            state, browser = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            pending[state] = (browser, now + LIFETIME)
            params = urlencode(dict(client_id=self.client_id, response_type="code", scope="identify",
                                    redirect_uri=redirect, state=state))
            result = web.Response(status=302, headers={"Location": "https://discord.com/oauth2/authorize?" + params})
            result.set_cookie(state_cookie, browser, path="/", secure=secure, httponly=True,
                              samesite="Lax", max_age=LIFETIME)
            return result

        async def callback(request):
            state = request.query.get("state", "")
            browser, expiry = pending.get(state, ("", 0))
            if expiry <= time.monotonic() or not secrets.compare_digest(
                    browser.encode(), request.cookies.get(state_cookie, "").encode()):
                return login_page("Sign-in expired. Start again in this browser.", 403)
            del pending[state]
            code = request.query.get("code")
            if not code or request.query.get("error") or request.query.get("iss", "https://discord.com") != "https://discord.com":
                return login_page("Discord sign-in was cancelled or invalid.", 400)
            try:
                user = await self.identity(code, redirect)
            except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, ValueError, TypeError):
                user = None
            if not user:
                return login_page("Could not verify Discord sign-in. Please try again.", 502)
            if user != self.owner_id:
                return login_page("This Discord account does not have ledger access.", 403)
            response = issue_session()
            response.set_cookie(state_cookie, "", path="/", secure=secure, httponly=True, max_age=0)
            return response

        app.router.add_get("/auth/discord", start, allow_head=False)
        app.router.add_get(CALLBACK, callback, allow_head=False)
