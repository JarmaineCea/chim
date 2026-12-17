"""Optional single-owner HTTPS service for the Amaya ledger."""
import asyncio
import logging
import os
import secrets
import shutil
import sqlite3
import ssl
import tempfile
import time
from collections import deque
from contextlib import closing, suppress
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web
from .discord_login import DiscordLogin
from .server import ASSETS, ROOT, Ledger, today

COOKIE = "__Host-amaya"
LOCAL_ORIGIN = "http://127.0.0.1:8765"
TTL = 8 * 3600
log = logging.getLogger("amaya")


def backup(ledger, folder):
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = folder / today()
    if target.exists():
        return
    stage = Path(tempfile.mkdtemp(dir=folder))
    try:
        for src, name in [(ledger.source, "bot.db"), (ledger.store, "amaya-ledger.db")]:
            with closing(sqlite3.connect(src.as_uri()+"?mode=ro", uri=True)) as db, \
                    closing(sqlite3.connect(stage / name)) as out:
                db.backup(out, pages=256)
                if out.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise RuntimeError("Backup verification failed")
        (stage / ".amaya").touch()
        stage.rename(target)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    snapshots = sorted(p for p in folder.glob("????-??-??") if (p / ".amaya").is_file())
    for old in snapshots[:-7]:
        if old.is_symlink() or old.resolve().parent != folder.resolve():
            continue
        if {f.name for f in old.iterdir()} == {"bot.db","amaya-ledger.db",".amaya"}:
            for file in old.iterdir():
                file.unlink()
            old.rmdir()


async def schedule(ledger, folder):
    while True:
        try:
            await asyncio.to_thread(backup, ledger, folder)
        except Exception:
            log.exception("Backup failed. Check disk space and folder permissions.")
        await asyncio.sleep(1800)


def application(ledger, origin, password, proxy=None, *, discord_login=None, local=False):
    url = urlsplit(origin)
    if local:
        if origin != LOCAL_ORIGIN or proxy:
            raise ValueError("The local ledger must use the fixed loopback address.")
    elif (url.scheme != "https" or not url.hostname or url.username is not None
            or origin != "https://" + url.netloc):
        raise ValueError("Set LEDGER_ORIGIN to the exact https://host[:port] without a path.")
    if (password or not discord_login) and len(password.strip()) < 16:
        raise ValueError("Set a unique LEDGER_PASSWORD of at least 16 characters.")
    cookie = "amaya-local" if local else COOKIE
    sessions, failures = {}, deque()

    @web.middleware
    async def guard(request, handler):
        secure = request.secure or (proxy and request.remote == proxy and
                                   request.headers.get("X-Forwarded-Proto") == "https")
        if local:
            secure = request.remote == "127.0.0.1"
        if not secure or request.host.lower() != url.netloc.lower():
            raise web.HTTPForbidden()
        if request.method == "POST" and request.headers.get("Origin") != origin:
            raise web.HTTPForbidden()
        try:
            result = await handler(request)
        except web.HTTPException as error:
            result = error
        result.headers.update({
            "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                       "img-src 'self' data:; frame-ancestors 'none'; "
                                       "base-uri 'none'; form-action 'self'"})
        if isinstance(result, web.HTTPException):
            raise result
        return result

    app = web.Application(middlewares=[guard], client_max_size=16384)

    def authenticated(request):
        return sessions.get(request.cookies.get(cookie), 0) > time.monotonic()

    def login_page(message="", status=200):
        html = (ROOT / "login.html").read_text(encoding="utf8")
        if discord_login:
            html = html.replace("<!--discord-->", '<a href="/auth/discord">Sign in with Discord</a>')
        if not password:
            html = html.partition("<!--password-->")[0] + html.partition("<!--endpassword-->")[2]
        return web.Response(text=html.replace("<!--notice-->", message),
                            content_type="text/html", status=status)

    async def login(request):
        if request.content_type != "application/x-www-form-urlencoded":
            raise web.HTTPUnsupportedMediaType()
        form = await request.post()
        now = time.monotonic()
        while failures and failures[0] <= now - 60:
            failures.popleft()
        if len(failures) >= 8:
            return login_page("Too many attempts. Try again in a minute.", 429)
        if not secrets.compare_digest(form.get("password", "").encode(), password.encode()):
            failures.append(now)
            return login_page("Incorrect password. Try again.", 401)
        return issue_session()

    def issue_session():
        now = time.monotonic()
        for key in list(sessions):
            if sessions[key] <= now:
                del sessions[key]
        if len(sessions) >= 16:
            del sessions[next(iter(sessions))]
        key = secrets.token_urlsafe(32)
        sessions[key] = now + TTL
        response = web.Response(status=303, headers={"Location": "/"})
        response.set_cookie(cookie, key, secure=not local, httponly=True,
                            samesite="Lax" if discord_login else "Strict",
                            path="/", max_age=TTL)
        return response

    async def logout(request):
        sessions.pop(request.cookies.get(cookie), None)
        response = web.Response(status=303, headers={"Location": "/"})
        response.set_cookie(cookie, "", secure=not local, httponly=True, path="/", max_age=0)
        return response

    async def asset(request):
        if request.path == "/" and not authenticated(request):
            return login_page()
        name, mime = ASSETS[request.path]
        body = (ROOT / name).read_bytes()
        if request.path == "/":
            body = body.replace(b"<span>Private on this PC</span>", b'<form action="/logout" method="post"><button>Sign out</button></form>')
        return web.Response(body=body, content_type=mime, charset="utf-8")

    async def api(request):
        if not authenticated(request):
            return web.json_response({"error": "Sign in again."}, status=401)
        try:
            if request.method == "POST":
                if request.content_type != "application/json":
                    raise web.HTTPUnsupportedMediaType()
                result = await asyncio.to_thread(ledger.save, await request.json())
            else:
                result = await asyncio.to_thread(ledger.read, request.headers.get("X-Shop",""))
            return web.json_response(result)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except sqlite3.Error:
            return web.json_response({"error":"Database unavailable. Please retry."}, status=503)

    for path in ASSETS:
        app.router.add_get(path, asset)
    app.router.add_get("/api", api)
    app.router.add_post("/api", api)
    if password:
        app.router.add_post("/login", login)
    if discord_login:
        discord_login.install(app, origin, cookie, not local, login_page, issue_session)
    app.router.add_post("/logout", logout)
    return app


async def start_dashboard(source):
    env = os.environ
    source = Path(source).resolve()
    folder = source.parent
    ledger = Ledger(source, Path(env.get("LEDGER_PATH") or folder / "amaya-ledger.db"))
    proxy = env.get("LEDGER_PROXY_IP")
    app = application(ledger, env.get("LEDGER_ORIGIN",""), env.get("LEDGER_PASSWORD",""), proxy,
                      discord_login=DiscordLogin.from_env(env))
    context = None
    if not proxy:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(env["LEDGER_CERT"], env["LEDGER_KEY"])
    port = int(env.get("LEDGER_PORT") or env.get("PORT") or "8443")
    if not 1 <= port <= 65535:
        raise ValueError("Invalid ledger port")
    host = env.get("LEDGER_BIND") or ("127.0.0.1" if proxy else "0.0.0.0")

    async def backups(app):
        task = asyncio.create_task(schedule(ledger, folder / "amaya-backups"))
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app.cleanup_ctx.append(backups)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, host, port, ssl_context=context).start()
    except BaseException:
        await runner.cleanup()
        raise
    log.info("Amaya listening on port %d", port)
    return runner
