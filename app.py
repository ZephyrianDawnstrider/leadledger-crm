"""Local-only reference CRM. Standard library only; all demo contacts are fictional."""
import argparse
import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

STAGES = ("New", "Qualified", "Proposal", "Won")
OWNERS = ("Unassigned", "Avery", "Casey", "Jordan")
STATIC = Path(__file__).resolve().with_name("static")
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+\Z")
SEED = [
    ("Harborlight Studio", "Nora Chen", "nora@harborlight.example", "Qualified", "Avery"),
    ("Northstar Paper", "Milo Ortiz", "milo@northstarpaper.example", "New", "Unassigned"),
    ("Evermint Supply", "Iris Malik", "iris@evermint.example", "Proposal", "Casey"),
    ("Aster Workshop", "Sam Rao", "sam@asterworkshop.example", "Won", "Jordan"),
    ("Juniper & Co.", "Ellis Park", "ellis@juniper.example", "Qualified", "Casey"),
    ("Grove Equipment", "Alex Noor", "alex@groveequipment.example", "New", "Unassigned"),
]


class Invalid(ValueError):
    """Client input failed validation."""


def fields(record, names):
    if not isinstance(record, dict) or set(record) != set(names):
        raise Invalid("Expected exactly these fields: " + ", ".join(names))


def tidy(value, label, limit=100):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= limit:
        raise Invalid(f"{label} must be non-empty text (up to {limit} characters).")
    if any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value):
        raise Invalid(f"{label} cannot contain control characters or invalid Unicode.")
    return value.strip()


class Store:
    def __init__(self, path):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
          PRAGMA foreign_keys = ON;
          CREATE TABLE IF NOT EXISTS leads(
            id INTEGER PRIMARY KEY, company TEXT NOT NULL, contact TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE, stage TEXT NOT NULL, owner TEXT NOT NULL
          );
          CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY, kind TEXT NOT NULL, detail TEXT NOT NULL,
            lead_id INTEGER REFERENCES leads(id),
            at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
          );
          CREATE TABLE IF NOT EXISTS deliveries(
            id TEXT PRIMARY KEY, canonical_payload TEXT NOT NULL, receipt TEXT NOT NULL
          );
        """)
        with self.transaction() as db:
            if not db.execute("SELECT 1 FROM leads LIMIT 1").fetchone():
                db.executemany(
                    "INSERT INTO leads(company,contact,email,stage,owner) VALUES(?,?,?,?,?)", SEED
                )
                self.event(db, "seed", "Loaded six fictional contacts for the demo.")

    @contextmanager
    def transaction(self):
        with self.lock, self.db as db:
            yield db

    @staticmethod
    def event(db, kind, detail, lead_id=None):
        db.execute("INSERT INTO events(kind,detail,lead_id) VALUES(?,?,?)", (kind, detail, lead_id))

    def snapshot(self):
        with self.transaction() as db:
            return {
                "leads": [dict(row) for row in db.execute("SELECT * FROM leads ORDER BY id")],
                "events": [dict(row) for row in db.execute("SELECT * FROM events ORDER BY id DESC LIMIT 40")],
                "owners": OWNERS, "stages": STAGES,
            }

    def ingest(self, body):
        fields(body, ("delivery_id", "leads"))
        delivery = tidy(body["delivery_id"], "Delivery ID", 64)
        if not re.fullmatch(r"[A-Za-z0-9_-]+", delivery):
            raise Invalid("Delivery ID may contain only letters, digits, hyphens and underscores.")
        if not isinstance(body["leads"], list) or not 1 <= len(body["leads"]) <= 50:
            raise Invalid("Supply an array of 1–50 leads.")
        incoming = []
        for record in body["leads"]:
            fields(record, ("company", "contact", "email"))
            company = tidy(record["company"], "Company")
            contact = tidy(record["contact"], "Contact")
            email = tidy(record["email"], "Email", 254).lower()
            if not EMAIL.fullmatch(email):
                raise Invalid("Provide a valid contact email address.")
            incoming.append((company, contact, email))
        payload = json.dumps(incoming, ensure_ascii=True, separators=(",", ":"))
        with self.transaction() as db:
            previous = db.execute("SELECT * FROM deliveries WHERE id = ?", (delivery,)).fetchone()
            if previous:
                if previous["canonical_payload"] != payload:
                    return 409, {"error": "That delivery ID is already bound to different content."}
                return 200, {**json.loads(previous["receipt"]), "replayed": True}
            created, duplicates = 0, 0
            for company, contact, email in incoming:
                cur = db.execute(
                    "INSERT INTO leads(company, contact, email, stage, owner) VALUES(?,?,?,'New','Unassigned') "
                    "ON CONFLICT(email) DO NOTHING", (company, contact, email),
                )
                if cur.rowcount:
                    created += 1
                    self.event(db, "lead_added", f"{company} added from delivery {delivery}.", cur.lastrowid)
                else:
                    duplicates += 1
            result = {"delivery_id": delivery, "created": created, "duplicates": duplicates}
            db.execute("INSERT INTO deliveries VALUES(?,?,?)", (delivery, payload, json.dumps(result)))
            self.event(db, "delivery", f"{delivery}: {created} created, {duplicates} duplicate(s) skipped.")
            return 201, {**result, "replayed": False}

    def update(self, key, body):
        fields(body, ("owner", "stage"))
        owner, stage = body["owner"], body["stage"]
        if owner not in OWNERS or stage not in STAGES:
            raise Invalid("Select a listed stage and owner.")
        with self.transaction() as db:
            prior = db.execute("SELECT * FROM leads WHERE id=?", (key,)).fetchone()
            if prior is None:
                return 404, {"error": "Lead not found."}
            actual = [(field, prior[field], value) for field, value in (("owner", owner), ("stage", stage))
                      if prior[field] != value]
            if actual:
                db.execute("UPDATE leads SET owner=?,stage=? WHERE id=?", (owner, stage, key))
                for field, old, new in actual:
                    self.event(db, field, f"{prior['company']}: {old} → {new}.", key)
            return 200, {"changed": bool(actual)}


class Handler(BaseHTTPRequestHandler):
    server_version = "LeadLedger/1.0"
    assets = {"/": ("index.html", "text/html"), "/app.css": ("app.css", "text/css"),
              "/app.js": ("app.js", "text/javascript")}
    protocol_version = "HTTP/1.0"

    def respond(self, status, body, content_type="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def allowed_host(self):
        return self.headers.get("Host") in {
            f"localhost:{self.server.server_port}", f"127.0.0.1:{self.server.server_port}"
        }

    def do_GET(self):
        if not self.allowed_host():
            return self.respond(403, {"error": "Only the loopback demo host is supported."})
        path = urlsplit(self.path).path
        if path == "/api/dashboard":
            return self.respond(200, self.server.store.snapshot())
        if path in self.assets:
            filename, content_type = self.assets[path]
            return self.respond(200, (STATIC / filename).read_bytes(), content_type)
        return self.respond(404, {"error": "Not found."})

    def do_POST(self):
        origin = self.headers.get("Origin")
        if not self.allowed_host() or (origin and origin != f"http://{self.headers.get('Host')}"):
            return self.respond(403, {"error": "Only same-origin demo requests are supported."})
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            return self.respond(415, {"error": "Use application/json."})
        value = self.headers.get("Content-Length", "")
        if not value.isascii() or not value.isdecimal() or len(value) > 5 or not 1 <= int(value) <= 16384:
            return self.respond(400, {"error": "Send a JSON body of at most 16 KiB."})
        try:
            body = json.loads(self.rfile.read(int(value)).decode("utf-8"))
            path = urlsplit(self.path).path
            if path == "/api/webhook":
                return self.respond(*self.server.store.ingest(body))
            match = re.fullmatch(r"/api/leads/([1-9][0-9]{0,9})", path)
            if match:
                return self.respond(*self.server.store.update(int(match[1]), body))
            return self.respond(404, {"error": "Not found."})
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            return self.respond(400, {"error": "Invalid JSON."})
        except Invalid as exc:
            return self.respond(422, {"error": str(exc)})


def create_server(port, database):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.store = Store(database)
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", default="leadledger.sqlite3")
    args = parser.parse_args()
    server = create_server(args.port, args.db)
    print(f"LeadLedger demo: http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.store.db.close()


if __name__ == "__main__":
    main()
