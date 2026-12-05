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
ROLE_DATABASE_ID = 0x4C4C5233
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+\Z")
SEED = [
    ("Harborlight Studio", "Nora Chen", "nora@harborlight.example", "Qualified", "Avery"),
    ("Northstar Paper", "Milo Ortiz", "milo@northstarpaper.example", "New", "Unassigned"),
    ("Evermint Supply", "Iris Malik", "iris@evermint.example", "Proposal", "Casey"),
    ("Aster Workshop", "Sam Rao", "sam@asterworkshop.example", "Won", "Jordan"),
    ("Juniper & Co.", "Ellis Park", "ellis@juniper.example", "Qualified", "Casey"),
    ("Grove Equipment", "Alex Noor", "alex@groveequipment.example", "New", "Unassigned"),
]


# Ordinal fixture addresses are reserved .example data; none are real accounts.
EXTRA_ACCOUNTS = (
    "Maple Threadworks", "Beacon Housewares", "Wren & Willow", "Aspen Field Goods",
    "Dovetail Textiles", "Cinder Home", "Fernline Foods", "Pinecrest Paper",
    "Clearbrook Tools", "Thistle Market", "Cobalt Atelier", "Hearthside Editions",
    "Sprig & Stone", "Sable Press", "Osprey Hardware", "Sunnybank Goods",
    "Clover & Loom", "Hollow Tree Coffee", "Redridge Outfitters", "Sandbar Storage",
    "Mosslight Design", "Granite Orchard", "Coastline Roasters", "Saffron Desk",
    "Ivy Ridge Supply", "Bramble Botanics", "Orchid Foundry", "Windrow Packaging",
    "Shorebird Goods", "Glacier Note", "Elmcrest Glass", "Oakfield Furniture",
    "Marigold Studio", "Foxglove Lighting", "Driftwood Paper", "Meridian Workshop",
)
GIVEN = ("Morgan", "Dev", "Noel", "Jamie", "Reese", "Nico", "Rowan", "Kit", "Taylor")
FAMILY = ("Lane", "Patel", "Roy", "Stone", "Park", "Gupta", "Dale", "Shaw", "Grove")
EXPANDED_STAGES = (
    "Qualified", "New", "Proposal", "Qualified", "New", "Won", "Qualified",
    "Proposal", "New", "Qualified", "Proposal", "New",
)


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
    def __init__(self, path, expanded_demo=False):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        if not getattr(self, "role_mode", False) and self.db.execute("PRAGMA application_id").fetchone()[0] == ROLE_DATABASE_ID:
            self.db.close()
            raise ValueError("A role workspace database cannot be opened by the legacy demo.")
        self.db.execute("PRAGMA foreign_keys = ON")
        role_mode = getattr(self, "role_mode", False)
        if role_mode:
            self.db.executescript("""
              CREATE TABLE IF NOT EXISTS teams(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE);
              INSERT OR IGNORE INTO teams(id,name) VALUES(1,'North'),(2,'South');
              CREATE TABLE IF NOT EXISTS leads(
                id INTEGER PRIMARY KEY, company TEXT NOT NULL, contact TEXT NOT NULL,
                email TEXT NOT NULL, stage TEXT NOT NULL, owner TEXT NOT NULL,
                team_id INTEGER NOT NULL DEFAULT 1 REFERENCES teams(id),
                amount_cents INTEGER NOT NULL DEFAULT 0 CHECK(amount_cents BETWEEN 0 AND 99999999),
                last_activity_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
                UNIQUE(team_id,email)
              );
            """)
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS leads(
            id INTEGER PRIMARY KEY, company TEXT NOT NULL, contact TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE, stage TEXT NOT NULL, owner TEXT NOT NULL
          );
          CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY, kind TEXT NOT NULL, detail TEXT NOT NULL,
            lead_id INTEGER REFERENCES leads(id),
            at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
          );
          CREATE TABLE IF NOT EXISTS tasks(
            id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL REFERENCES leads(id),
            title TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
            completed_at TEXT
          );
          CREATE INDEX IF NOT EXISTS tasks_lead ON tasks(lead_id, id);
          CREATE INDEX IF NOT EXISTS events_lead ON events(lead_id, id);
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
                if expanded_demo:
                    self.expanded_seed(db)

    def expanded_seed(self, db):
        for index, company in enumerate(EXTRA_ACCOUNTS):
            stage = EXPANDED_STAGES[index % len(EXPANDED_STAGES)]
            owner = "Unassigned" if stage == "New" and index % 3 != 0 else OWNERS[(index % 3) + 1]
            contact = f"{GIVEN[index % len(GIVEN)]} {FAMILY[(index // 2) % len(FAMILY)]}"
            email = f"contact{index + 1:02d}@leadledger.example"
            db.execute("INSERT INTO leads(company,contact,email,stage,owner) VALUES(?,?,?,?,?)",
                       (company, contact, email, stage, owner))
        self.event(db, "seed", "Expanded workspace to 42 fictional contacts.")
        db.execute("INSERT INTO tasks(lead_id,title) VALUES(?,?)", (3, "Confirm sample delivery address"))
        db.execute("INSERT INTO tasks(lead_id,title,completed_at) VALUES(?,?,datetime('now'))",
                   (1, "Capture discovery notes"))
        self.event(db, "task_completed", "Follow-up completed: Capture discovery notes.", 1)
        self.event(db, "task_created", "Follow-up added: Confirm sample delivery address.", 3)
        self.event(db, "stage", "Aster Workshop: Proposal → Won.", 4)
        self.event(db, "owner", "Maple Threadworks: Unassigned → Avery.", 7)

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


    def touch_lead(self, db, key):
        if getattr(self, "role_mode", False):
            db.execute("UPDATE leads SET last_activity_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?", (key,))

    def detail(self, key):
        with self.transaction() as db:
            lead = db.execute("SELECT * FROM leads WHERE id = ?", (key,)).fetchone()
            if not lead:
                return 404, {"error": "Lead not found."}
            events = db.execute(
                "SELECT * FROM events WHERE lead_id = ? ORDER BY id DESC LIMIT 60", (key,)
            )
            tasks = db.execute(
                "SELECT * FROM tasks WHERE lead_id = ? ORDER BY completed_at IS NOT NULL, id DESC", (key,)
            )
            return 200, {"lead": dict(lead), "events": [dict(e) for e in events],
                         "tasks": [dict(t) for t in tasks]}

    def add_task(self, lead_id, body):
        fields(body, ("title",))
        title = tidy(body["title"], "Follow-up", 120)
        with self.transaction() as db:
            if not db.execute("SELECT 1 FROM leads WHERE id = ?", (lead_id,)).fetchone():
                return 404, {"error": "Lead not found."}
            task_id = db.execute("INSERT INTO tasks(lead_id,title) VALUES(?,?)", (lead_id,title)).lastrowid
            self.event(db, "task_created", f"Follow-up added: {title}.", lead_id)
            self.touch_lead(db, lead_id)
            return 201, {"id": task_id}

    def complete_task(self, lead_id, task_id, body):
        fields(body, ())
        with self.transaction() as db:
            task = db.execute("SELECT * FROM tasks WHERE id = ? AND lead_id = ?", (task_id, lead_id)).fetchone()
            if not task:
                return 404, {"error": "Follow-up not found on this lead."}
            if task["completed_at"] is not None:
                return 200, {"changed": False}
            db.execute("UPDATE tasks SET completed_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id = ?", (task_id,))
            self.event(db, "task_completed", f"Follow-up completed: {task['title']}.", lead_id)
            self.touch_lead(db, lead_id)
            return 200, {"changed": True}

    def ingest(self, body, *, team_id=None):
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
        scoped_delivery = f"team:{team_id}:{delivery}" if team_id is not None else delivery
        with self.transaction() as db:
            previous = db.execute("SELECT * FROM deliveries WHERE id = ?", (scoped_delivery,)).fetchone()
            if previous:
                if previous["canonical_payload"] != payload:
                    return 409, {"error": "That delivery ID is already bound to different content."}
                return 200, {**json.loads(previous["receipt"]), "replayed": True}
            created, duplicates = 0, 0
            for company, contact, email in incoming:
                if team_id is None:
                    cur = db.execute(
                        "INSERT INTO leads(company, contact, email, stage, owner) VALUES(?,?,?,'New','Unassigned') "
                        "ON CONFLICT(email) DO NOTHING", (company, contact, email),
                    )
                else:
                    cur = db.execute(
                        "INSERT INTO leads(company,contact,email,stage,owner,team_id,last_activity_at) "
                        "VALUES(?,?,?,'New','Unassigned',?,strftime('%Y-%m-%dT%H:%M:%SZ','now')) "
                        "ON CONFLICT(team_id,email) DO NOTHING", (company, contact, email, team_id),
                    )
                if cur.rowcount:
                    created += 1
                    self.event(db, "lead_added", f"{company} added from delivery {delivery}.", cur.lastrowid)
                else:
                    duplicates += 1
            result = {"delivery_id": delivery, "created": created, "duplicates": duplicates}
            db.execute("INSERT INTO deliveries VALUES(?,?,?)", (scoped_delivery, payload, json.dumps(result)))
            self.event(db, "delivery", f"{delivery}: {created} created, {duplicates} duplicate(s) skipped.")
            return 201, {**result, "replayed": False}

    def update(self, key, body, *, permitted_owners=OWNERS, amount_cents=None):
        fields(body, ("owner", "stage"))
        owner, stage = body["owner"], body["stage"]
        if owner not in permitted_owners or stage not in STAGES:
            raise Invalid("Select a listed stage and owner.")
        with self.transaction() as db:
            prior = db.execute("SELECT * FROM leads WHERE id=?", (key,)).fetchone()
            if prior is None:
                return 404, {"error": "Lead not found."}
            actual = [(field, prior[field], value) for field, value in (("owner", owner), ("stage", stage))
                      if prior[field] != value]
            amount_changed = amount_cents is not None and prior["amount_cents"] != amount_cents
            if actual:
                db.execute("UPDATE leads SET owner=?,stage=? WHERE id=?", (owner, stage, key))
                for field, old, new in actual:
                    self.event(db, field, f"{prior['company']}: {old} → {new}.", key)
            if amount_changed:
                db.execute("UPDATE leads SET amount_cents=? WHERE id=?", (amount_cents, key))
                self.event(db, "amount", f"{prior['company']}: deal amount updated.", key)
            if actual or amount_changed:
                self.touch_lead(db, key)
            return 200, {"changed": bool(actual) or amount_changed}


class Handler(BaseHTTPRequestHandler):
    server_version = "LeadLedger/2.0"
    assets = {"/": ("index.html", "text/html"), "/app.css": ("app.css", "text/css"),
              "/app.js": ("app.js", "text/javascript")}
    protocol_version = "HTTP/1.0"

    def respond(self, status, body, content_type="application/json", *, headers=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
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
        match = re.fullmatch(r"/api/leads/([1-9][0-9]{0,9})", path)
        if match:
            return self.respond(*self.server.store.detail(int(match[1])))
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
            match = re.fullmatch(r"/api/leads/([1-9][0-9]{0,9})/tasks", path)
            if match:
                return self.respond(*self.server.store.add_task(int(match[1]), body))
            match = re.fullmatch(r"/api/leads/([1-9][0-9]{0,9})/tasks/([1-9][0-9]{0,9})/complete", path)
            if match:
                return self.respond(*self.server.store.complete_task(int(match[1]), int(match[2]), body))
            return self.respond(404, {"error": "Not found."})
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            return self.respond(400, {"error": "Invalid JSON."})
        except Invalid as exc:
            return self.respond(422, {"error": str(exc)})


def create_server(port, database, expanded_demo=False, *, role_mode=False):
    if role_mode:
        from rbac import WorkspaceHandler, WorkspaceStore
        handler, store = WorkspaceHandler, WorkspaceStore(database)
    else:
        handler, store = Handler, Store(database, expanded_demo)
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.store = store
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", help="SQLite path or :memory:")
    parser.add_argument("--legacy-demo", action="store_true", help="Run the separate single-user v2 demo")
    parser.add_argument("--expanded-demo", action="store_true", help="Use the expanded fictional fixture in legacy mode too")
    args = parser.parse_args()
    database = args.db or ("leadledger.sqlite3" if args.legacy_demo else "leadledger-workspace.sqlite3")
    try:
        server = create_server(args.port, database, args.expanded_demo, role_mode=not args.legacy_demo)
    except ValueError as exc:
        parser.error(str(exc))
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
