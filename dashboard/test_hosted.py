import shutil
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from aiohttp.test_utils import TestClient, TestServer
from dashboard.hosted import COOKIE, application, backup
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

    async def test_bad_config_and_throttling(self):
        with self.assertRaises(ValueError):
            application(self.ledger, self.origin, "short")
        with self.assertRaises(ValueError):
            application(self.ledger, "http://example.org", self.password)
        for attempt in range(9):
            result = await self.client.post("/login", headers=self.headers, data={"password":"bad"})
            self.assertEqual(result.status, 401 if attempt < 8 else 429)
