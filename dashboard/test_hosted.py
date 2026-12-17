import shutil
import sqlite3
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from aiohttp import DummyCookieJar
from aiohttp.test_utils import TestClient, TestServer
from dashboard.hosted import COOKIE, LOCAL_ORIGIN, application, backup
from dashboard.discord_login import CALLBACK, DiscordLogin
from dashboard.server import Ledger, today


class HostedTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        source = self.folder / "bot.db"
        with closing(sqlite3.connect(source)) as db:
            db.executescript("""
                CREATE TABLE ticket_config(guild_id);
                INSERT INTO ticket_config VALUES(2);
                CREATE TABLE queue_orders(id,guild_id,message_id,item,quantity,payment,price,status,created_at);
                INSERT INTO queue_orders VALUES
                (1,1,123,'Item',3,'GCash','99.90','delivered','2025-01-01 16:00:00');
            """)
        self.ledger = Ledger(source, self.folder / "ledger.db")
        self.origin = "https://shop.example"
        self.password = "test fixture only"
        app = application(self.ledger, self.origin, self.password, "127.0.0.1")
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.headers = {"Host":"shop.example", "Origin":self.origin, "X-Forwarded-Proto":"https"}

    async def test_session_and_restore(self):
        client, headers = self.client, self.headers
        self.assertEqual((await client.get("/api")).status, 403)
        self.assertEqual((await client.get("/api", headers=headers)).status, 401)
        page = await client.get("/", headers=headers)
        self.assertIn("Ledger password", await page.text())
        result = await client.post("/login", headers=headers, data={"password":self.password},
                                   allow_redirects=False)
        self.assertEqual(result.status, 303)
        cookie = result.cookies[COOKIE]
        self.assertTrue(cookie["secure"] and cookie["httponly"])
        headers["Cookie"] = COOKIE + "=" + cookie.value
        self.assertIn("Sign out", await (await client.get("/", headers=headers)).text())
        sale = (await (await client.get("/api", headers=headers)).json())["entries"][0]
        change = dict(sale, guild="1", cost=5000)
        forged = dict(headers, Origin="https://other.example")
        self.assertEqual((await client.post("/api", headers=forged, json=change)).status, 403)
        self.assertEqual((await client.post("/api", headers=headers, json=change)).status, 200)
        other = await client.get("/api", headers=dict(headers, **{"X-Shop":"2"}))
        self.assertEqual((await other.json())["entries"], [])
        await client.post("/logout", headers=headers, allow_redirects=False)
        self.assertEqual((await client.get("/api", headers=headers)).status, 401)
        folder = self.folder / "snapshots"
        backup(self.ledger, folder)
        backup(self.ledger, folder)
        restored = self.folder / "restored"
        shutil.copytree(folder / today(), restored)
        copy = Ledger(restored / "bot.db", restored / "amaya-ledger.db")
        self.assertEqual(copy.read()["entries"][0]["cost"], 5000)

    async def test_discord_owner(self):
        oauth = DiscordLogin("123456789012345678", "fixture", "987654321012345678")
        for local in (False, True):
            origin = LOCAL_ORIGIN if local else self.origin
            app = application(self.ledger, origin, "" if local else self.password,
                              None if local else "127.0.0.1", local=local, discord_login=oauth)
            client = TestClient(TestServer(app), cookie_jar=DummyCookieJar())
            await client.start_server()
            self.addAsyncCleanup(client.close)
            headers = dict(self.headers, Host=urlsplit(origin).netloc, Origin=origin)
            page = await (await client.get("/", headers=headers)).text()
            self.assertIn("Sign in with Discord", page)
            self.assertEqual("Ledger password" in page, not local)
            if local:
                self.assertEqual((await client.post("/login", headers=headers, data={"password":""})).status, 404)
            name = "amaya-local" if local else COOKIE
            for owner in (False, True):
                start = await client.get("/auth/discord", headers=headers, allow_redirects=False)
                target = urlsplit(start.headers["Location"])
                self.assertEqual(target.netloc, "discord.com")
                query = parse_qs(target.query)
                self.assertEqual(query["scope"], ["identify"])
                self.assertEqual(query["redirect_uri"], [origin + CALLBACK])
                state = query["state"][0]
                cookie = start.cookies[name + "-state"]
                self.assertEqual(cookie["samesite"], "Lax")
                callback = CALLBACK + "?code=test&state=" + state
                bound = dict(headers, Cookie=name + "-state=" + cookie.value)
                with patch.object(DiscordLogin, "identity", return_value=oauth.owner_id if owner else "other") as verify:
                    self.assertEqual((await client.get(callback, headers=headers)).status, 403)
                    verify.assert_not_awaited()
                    result = await client.get(callback, headers=bound, allow_redirects=False)
                    verify.assert_awaited_once_with("test", origin + CALLBACK)
                    self.assertEqual((await client.get(callback, headers=bound)).status, 403)
                if not owner:
                    self.assertEqual(result.status, 403)
                    self.assertNotIn(name, result.cookies)
                    continue
                self.assertEqual(result.status, 303)
                session = result.cookies[name]
                self.assertTrue(session["httponly"])
                self.assertEqual(bool(session["secure"]), not local)
                signed = dict(headers, Cookie=name + "=" + session.value)
                self.assertEqual((await client.get("/api", headers=signed)).status, 200)
                await client.post("/logout", headers=signed, allow_redirects=False)
                self.assertEqual((await client.get("/api", headers=signed)).status, 401)

    async def test_bad_config_and_throttling(self):
        with self.assertRaises(ValueError):
            DiscordLogin.from_env({"LEDGER_DISCORD_OWNER_ID": "123456789012345678"})
        with self.assertRaises(ValueError):
            application(self.ledger, "http://example.org", self.password, local=True)
        with self.assertRaises(ValueError):
            application(self.ledger, self.origin, "short")
        with self.assertRaises(ValueError):
            application(self.ledger, "http://example.org", self.password)
        for attempt in range(9):
            result = await self.client.post("/login", headers=self.headers, data={"password":"bad"})
            self.assertEqual(result.status, 401 if attempt < 8 else 429)
