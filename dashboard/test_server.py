import json
import sqlite3
import tempfile
import threading
import unittest
import uuid
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from dashboard.server import Ledger, serve


class ShopTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "bot.db"
        self.store = self.source.with_name("ledger.db")
        with closing(sqlite3.connect(self.source)) as db:
            db.executescript("""
                CREATE TABLE ticket_config(guild_id);
                INSERT INTO ticket_config VALUES(2);
                CREATE TABLE queue_orders(id,guild_id,message_id,item,quantity,payment,price,status,created_at);
                INSERT INTO queue_orders VALUES
                (1,1,123,'Item',3,'GCash','99.90','delivered','2025-01-01 16:00:00'),
                (2,1,456,'Other',1,'Maya','TBD','noted','2025-01-01 14:00:00');
            """)
        self.ledger = Ledger(self.source, self.store)

    def entry(self, kind, amount):
        return dict(guild="1", id="m-"+str(uuid.uuid4()), kind=kind, amount=amount,
                    date="2025-01-03", method="GCash", category="Other", title="Test", rev=0)

    def test_reset_keeps_future_imports(self):
        with closing(sqlite3.connect(self.store)) as db:
            db.executemany("INSERT INTO archived_orders VALUES (?,?)", [("1","q-123"),("1","q-456")])
            db.commit()
        self.assertEqual(self.ledger.read("1")["entries"], [])
        with closing(sqlite3.connect(self.source)) as db:
            db.execute("INSERT INTO queue_orders SELECT 3,1,789,item,quantity,payment,price,status,created_at FROM queue_orders WHERE id=1")
            db.commit()
        self.assertEqual([r["id"] for r in self.ledger.read("1")["entries"]], ["q-789"])

    def test_import_and_cost(self):
        original = self.source.read_bytes()
        sale, other = self.ledger.read()["entries"]
        self.assertEqual((sale["date"], sale["amount"]), ("2025-01-02", 9990))
        self.assertIsNone(other["amount"])
        change = dict(sale, guild="1", cost=5000, amount=1)
        result = self.ledger.save(change)["entries"][0]
        self.assertEqual((result["cost"], result["amount"]), (5000, 9990))
        with self.assertRaises(ValueError):
            self.ledger.save(change)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertFalse(self.ledger.read("2")["entries"])

    def test_refunds(self):
        refund = dict(self.entry("refund", 8000), parent="q-123")
        self.ledger.save(refund)
        with self.assertRaises(ValueError):
            self.ledger.save(dict(self.entry("refund", 1991), parent="q-123"))
        with self.assertRaises(ValueError):
            self.ledger.save(dict(id="q-123", guild="1", rev=0, excluded=True))
        self.ledger.save(dict(refund, rev=1, excluded=True))
        self.ledger.save(dict(self.entry("refund", 9990), parent="q-123"))

    def test_manual(self):
        expense = self.entry("expense", 3025)
        self.ledger.save(expense)
        self.ledger.save(dict(expense, rev=1, amount=3099))
        self.ledger.save(dict(self.entry("sale", 12999), cost=0))
        self.assertEqual(sum(r["amount"] for r in self.ledger.read()["entries"]
                             if r["status"]=="recorded"), 16098)
        with self.assertRaises(ValueError):
            self.ledger.save(self.entry("expense", -5))

    def test_local_api(self):
        server, url = serve(self.source, self.store)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        auth = {"Authorization": "Bearer "+url.split("#")[1]}
        for headers, status in [({},403), (dict(auth, Origin="https://example.com"),403), (auth,200)]:
            with closing(HTTPConnection(server.host, timeout=4)) as client:
                client.request("GET", "/api", headers=headers)
                response = client.getresponse()
                self.assertEqual(response.status, status)
                if status==200:
                    self.assertEqual(len(json.load(response)["entries"]), 2)
