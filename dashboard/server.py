"""Local-only Amaya dashboard. Reads Chim through a read-only SQLite connection."""
import argparse
import datetime as dt
import json
import os
import re
import secrets
import sqlite3
import webbrowser
from contextlib import closing
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PHT = dt.timezone(dt.timedelta(hours=8))
ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css")}


def today():
    return dt.datetime.now(PHT).date().isoformat()


def cents(raw):
    try:
        n = Decimal(str(raw))
        if not n.is_finite() or not 0 <= n <= 999999999 or n * 100 != int(n * 100):
            raise ValueError
        return int(n * 100)
    except (ValueError, InvalidOperation, OverflowError):
        raise ValueError("Use a peso amount with up to two decimal places.")


def field(data, key, maximum=120, required=True):
    text = data.get(key, "")
    if not isinstance(text, str) or len(text) > maximum or (required and not text.strip()):
        raise ValueError(f"Check the {key} field.")
    return text.strip()


def money(data, name):
    value = data.get(name)
    if type(value) is not int or not 0 <= value <= 99999999900:
        raise ValueError("Check the amount in pesos.")
    return value


class Ledger:
    def __init__(self, source, store):
        self.source, self.store = source.resolve(), store.resolve()
        if self.store == self.source:
            raise ValueError("The ledger must be separate from Chim.")
        with closing(sqlite3.connect(self.store)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS entries (
                guild TEXT, id TEXT, revision INTEGER, payload TEXT NOT NULL,
                PRIMARY KEY (guild,id))""")
            # Keep pre-launch orders out of the ledger without modifying Chim's queue.
            db.execute("""CREATE TABLE IF NOT EXISTS archived_orders (
                guild TEXT, id TEXT, PRIMARY KEY (guild,id))""")
            db.commit()

    def orders(self):
        if not self.source.is_file():
            raise ValueError("Chim database unavailable. Check the database path and refresh.")
        with closing(sqlite3.connect(self.source.as_uri()+"?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("""SELECT guild_id, message_id, id, item, quantity, payment, price,
                status, date(created_at,'+8 hours') AS day FROM queue_orders""").fetchall()
            groups = {str(r[0]) for r in db.execute("SELECT guild_id FROM ticket_config")}
        result = {}
        for row in rows:
            guild = str(row["guild_id"])
            groups.add(guild)
            key = "q-"+str(row["message_id"])
            try:
                amount = cents(row["price"])
            except ValueError:
                amount = None
            result.setdefault(guild, {})[key] = dict(id=key, number=row["id"], kind="sale",
                title=row["item"], qty=row["quantity"], method=row["payment"] or "Other",
                amount=amount, date=row["day"], status=row["status"], cost=None,
                excluded=False, rev=0, note="", category="Chim")
        return result, sorted(groups | set(result)) or ["local"]

    def snapshot(self, db, guild):
        orders, groups = self.orders()
        for server, key in db.execute("SELECT guild,id FROM archived_orders"):
            orders.get(server, {}).pop(key, None)
        stored = [r[0] for r in db.execute("SELECT DISTINCT guild FROM entries")]
        groups = sorted(set(groups + stored), key=lambda g: (-len(orders.get(g, {})), g))
        if not guild:
            guild = groups[0]
        if guild not in groups:
            raise ValueError("Select an existing server.")
        rows = orders.get(guild, {})
        for key, rev, raw in db.execute("SELECT id,revision,payload FROM entries WHERE guild=?", (guild,)):
            change = json.loads(raw)
            if key.startswith("q-") and key not in rows:
                continue
            rows.setdefault(key, {}).update(change, id=key, rev=rev)
        return dict(guild=guild, groups=groups, today=today(),
                    entries=sorted(rows.values(), key=lambda r:(r["date"] or "",r["id"]), reverse=True))

    def read(self, guild=""):
        with closing(sqlite3.connect(self.store)) as db:
            return self.snapshot(db, guild)

    def save(self, data):
        if not isinstance(data, dict):
            raise ValueError("Invalid entry.")
        guild, key = field(data,"guild"), field(data,"id")
        if type(data.get("excluded", False)) is not bool:
            raise ValueError("Invalid exclusion flag.")
        with closing(sqlite3.connect(self.store)) as db:
            db.execute("BEGIN IMMEDIATE")
            rows = {r["id"]:r for r in self.snapshot(db, guild)["entries"]}
            old = rows.get(key)
            expected = old["rev"] if old else 0
            if data.get("rev") != expected:
                raise ValueError("This entry changed. Refresh and try again.")
            if key.startswith("q-"):
                if not old:
                    raise ValueError("Order unavailable.")
                entry = {}
                sale = old
            else:
                if not re.fullmatch(r"m-[0-9a-f-]{36}", key):
                    raise ValueError("Invalid entry ID.")
                kind = field(data,"kind")
                if kind not in ("sale","expense","refund") or (old and old["kind"] != kind):
                    raise ValueError("Invalid transaction type.")
                day = dt.date.fromisoformat(field(data,"date")).isoformat()
                if day > today():
                    raise ValueError("Use today or an earlier date.")
                entry = dict(kind=kind, title=field(data,"title"), date=day, amount=money(data,"amount"),
                             method=field(data,"method",40), category=field(data,"category",50),
                             status="recorded")
                if not entry["amount"]:
                    raise ValueError("Enter an amount greater than zero.")
                sale = entry if kind=="sale" else None
                if kind=="refund":
                    parent = field(data,"parent")
                    entry["parent"] = parent
                    original = rows.get(parent)
                    if not data.get("excluded"):
                        if (not original or original["kind"]!="sale" or original["excluded"]
                                or original["status"] not in ("delivered","recorded")
                                or original["amount"] is None or day < original["date"]):
                            raise ValueError("Choose a completed sale on or before the refund date.")
                        refunded = sum(r["amount"] for r in rows.values() if r.get("parent")==parent
                                       and r["id"]!=key and not r["excluded"])
                        if refunded + entry["amount"] > original["amount"]:
                            raise ValueError("Refunds cannot exceed the original sale.")
            entry.update(note=field(data,"note",500,False), excluded=data.get("excluded") is True)
            if sale:
                entry["cost"] = None if data.get("cost") is None else money(data,"cost")
                refunds = [r for r in rows.values() if r.get("parent")==key and not r["excluded"]]
                if refunds and (entry["excluded"] or sum(r["amount"] for r in refunds)>sale["amount"]
                                or any(r["date"]<sale["date"] for r in refunds)):
                    raise ValueError("Adjust linked refunds first.")
            db.execute("INSERT OR REPLACE INTO entries VALUES (?,?,?,?)",
                       (guild,key,expected+1,json.dumps(entry)))
            db.commit()
        return self.read(guild)


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def respond(self, status, payload, mime="application/json"):
        if not isinstance(payload,bytes):
            payload=json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime+"; charset=utf-8")
        self.send_header("Content-Length",str(len(payload)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host:
            return self.respond(403, {"error":"Local access only."})
        if self.command=="GET" and self.path in ASSETS:
            path,mime=ASSETS[self.path]
            return self.respond(200,(ROOT/path).read_bytes(),mime)
        if self.path!="/api":
            return self.respond(404, {})
        if (not secrets.compare_digest(self.headers.get("Authorization","").encode(), self.server.auth)
                or self.headers.get("Origin","http://"+self.server.host)!="http://"+self.server.host):
            return self.respond(403, {"error":"Reopen the dashboard with Open-Amaya.cmd."})
        try:
            if self.command=="POST":
                size=int(self.headers.get("Content-Length","0"))
                if not 0<size<16384 or self.headers.get_content_type()!="application/json":
                    raise ValueError("Invalid form.")
                result=self.server.ledger.save(json.loads(self.rfile.read(size)))
            else:
                result=self.server.ledger.read(self.headers.get("X-Shop",""))
            self.respond(200,result)
        except ValueError as exc:
            self.respond(400,{"error":str(exc)})
        except sqlite3.Error:
            self.respond(503,{"error":"Could not read the shop database. Check Chim’s database and retry."})

    do_POST=do_GET


def serve(source,store):
    ledger=Ledger(source,store)
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    server.ledger=ledger
    server.host="127.0.0.1:"+str(server.server_port)
    key=secrets.token_urlsafe(32)
    server.auth=("Bearer "+key).encode()
    return server,"http://"+server.host+"/#"+key


if __name__=="__main__":
    local=ROOT.parent/"bot.db"
    fallback=Path.home()/"chim"/"bot.db"
    parser=argparse.ArgumentParser()
    parser.add_argument("--source",type=Path,default=Path(os.getenv("DATABASE_PATH") or
                        (local if local.exists() else fallback)))
    parser.add_argument("--store",type=Path,default=ROOT.parent/"amaya-ledger.db")
    parser.add_argument("--no-browser",action="store_true")
    args=parser.parse_args()
    if not args.source.is_file():
        parser.error("Chim database missing. Set --source to your bot.db path.")
    # Use the same sign-in methods as hosted mode, with a loopback-only listener.
    import sys
    from dotenv import dotenv_values
    if not __package__:
        sys.path.insert(0, str(ROOT.parent))
    from dashboard.discord_login import DiscordLogin
    env_file = ROOT.parent / ".env"
    if not env_file.is_file():
        env_file = args.source.resolve().parent / ".env"
    settings = {**dotenv_values(env_file, encoding="utf-8-sig"), **os.environ}
    discord_login = DiscordLogin.from_env(settings)
    password = settings.get("LEDGER_PASSWORD") or ""
    if discord_login or password:
        from aiohttp import web
        from dashboard.hosted import application, LOCAL_ORIGIN
        app = application(Ledger(args.source, args.store), LOCAL_ORIGIN, password,
                          discord_login=discord_login, local=True)
        def ready(_):
            print("Amaya | Press Ctrl+C to stop.", LOCAL_ORIGIN, flush=True)
            if not args.no_browser:
                webbrowser.open(LOCAL_ORIGIN)
        web.run_app(app, host="127.0.0.1", port=8765, access_log=None, print=ready)
        raise SystemExit
    server,url=serve(args.source,args.store)
    print("Amaya | Keep this window open. Press Ctrl+C to stop.\nPrivate link for this session:",url,flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
