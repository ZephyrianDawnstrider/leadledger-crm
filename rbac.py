"""Server-enforced roles for the fictional, loopback-only LeadLedger workspace."""

import csv
import hashlib
import hmac
import io
import json
import re
import secrets
import sqlite3
import threading
import time
from collections import Counter, deque
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from urllib.parse import urlsplit

from app import Handler, Invalid, ROLE_DATABASE_ID, STATIC, STAGES, Store, fields, tidy

ROLES = ("sales", "sales_manager", "business_head", "admin", "hr", "accounts")
SELLERS = ("sales", "sales_manager")
ROLE_LABELS = {
    "sales": "Sales representative", "sales_manager": "Sales manager",
    "business_head": "Business head", "admin": "Workspace administrator",
    "hr": "People operations", "accounts": "Accounts",
}
DEMO_PASSWORD = "demo-only-2026"
USERS = (
    ("avery", "Avery", "sales", 1),
    ("casey", "Casey", "sales", 1),
    ("jordan", "Jordan", "sales", 2),
    ("riley", "Riley", "sales", 2),
    ("morgan", "Morgan", "sales_manager", 1),
    ("priya", "Priya", "sales_manager", 2),
    ("director", "Quinn", "business_head", None),
    ("admin", "Sage", "admin", None),
    ("hr", "Reese", "hr", None),
    ("accounts", "Taylor", "accounts", None),
)
FORECAST_WEIGHTS = {"New": 10, "Qualified": 35, "Proposal": 70, "Won": 0}
STALE_DAYS = 7
LEAD_METRICS = f"""CAST(max(0,julianday('now')-julianday(l.last_activity_at)) AS INTEGER)
                  AS days_since_activity,
                  (l.stage!='Won' AND julianday('now')-julianday(l.last_activity_at)>={STALE_DAYS}) AS stale"""
SESSION_SECONDS = 3600
COOKIE_NAME = "leadledger_session"
RECORD = r"([1-9][0-9]{0,9})"


def password_record(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000)
    return salt, digest


def denied():
    return 403, {"error": "Your workspace role cannot access this action."}


def missing(label):
    return 404, {"error": label + " not found."}


def dto(rows):
    return [dict(row) for row in rows]


class WorkspaceStore(Store):
    role_mode = True

    def __init__(self, path):
        # Initializing against an existing single-user DB is deliberately unsupported.
        if path != ":memory:" and Path(path).is_file():
            with sqlite3.connect(path) as check:
                app_id = check.execute("PRAGMA application_id").fetchone()[0]
                existing = check.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' LIMIT 1").fetchone()
                if app_id not in (0, ROLE_DATABASE_ID) or (app_id == 0 and existing):
                    raise ValueError("Use a fresh database for the role workspace; legacy state is separate.")
        super().__init__(path, expanded_demo=True)
        self.lock = threading.RLock()
        self.sessions = {}
        self.failures = deque()
        self.dummy_password = password_record(secrets.token_urlsafe(32))
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE, role TEXT NOT NULL, team_id INTEGER REFERENCES teams(id),
            active INTEGER NOT NULL DEFAULT 1, salt BLOB NOT NULL, password_hash BLOB NOT NULL
          );
          CREATE TABLE IF NOT EXISTS invoices(
            id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL UNIQUE REFERENCES leads(id),
            amount_cents INTEGER NOT NULL CHECK(amount_cents>0), status TEXT NOT NULL CHECK(status IN ('issued','paid')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
            paid_at TEXT
          );
          CREATE TABLE IF NOT EXISTS workspace_audit(
            id INTEGER PRIMARY KEY, actor_id INTEGER NOT NULL REFERENCES users(id), actor_role TEXT NOT NULL,
            action TEXT NOT NULL, target TEXT NOT NULL,
            at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
          );
          CREATE INDEX IF NOT EXISTS leads_team_owner ON leads(team_id,owner);
        """)
        with self.transaction() as db:
            lead_columns = {row["name"] for row in db.execute("PRAGMA table_info(leads)")}
            team_columns = {row["name"] for row in db.execute("PRAGMA table_info(teams)")}
            migrated = "amount_cents" not in lead_columns
            if migrated:
                db.execute("ALTER TABLE leads ADD COLUMN amount_cents INTEGER NOT NULL DEFAULT 0 CHECK(amount_cents BETWEEN 0 AND 99999999)")
            if "last_activity_at" not in lead_columns:
                db.execute("ALTER TABLE leads ADD COLUMN last_activity_at TEXT NOT NULL DEFAULT '2000-01-01T00:00:00Z'")
                db.execute("UPDATE leads SET last_activity_at=strftime('%Y-%m-%dT%H:%M:%SZ','now')")
            if "target_cents" not in team_columns:
                db.execute("ALTER TABLE teams ADD COLUMN target_cents INTEGER NOT NULL DEFAULT 0 CHECK(target_cents>=0)")
                db.execute("UPDATE teams SET target_cents=CASE id WHEN 1 THEN 950000 WHEN 2 THEN 880000 ELSE 0 END")
            fresh = not db.execute("SELECT 1 FROM users LIMIT 1").fetchone()
            if fresh:
                db.executemany("INSERT INTO users(username,name,role,team_id,salt,password_hash) VALUES(?,?,?,?,?,?)",
                               ((*user, *password_record(DEMO_PASSWORD)) for user in USERS))
                # Team split is deterministic. Initial dealer names are fabricated.
                db.execute("""UPDATE leads SET team_id=2
                    WHERE id=4 OR (id>=8 AND id%2=0 AND id NOT IN (12,36))""")
                db.execute("""UPDATE leads SET owner=CASE
                    WHEN stage='New' AND id%3!=0 THEN 'Unassigned'
                    WHEN team_id=1 AND (id%4<2 OR id=7) THEN 'Avery'
                    WHEN team_id=1 THEN 'Casey'
                    WHEN id%4<2 THEN 'Jordan'
                    ELSE 'Riley' END WHERE id>=7""")
                # Two fictional invoices leave the first lead and several handoffs free for practice.
                db.execute("INSERT INTO invoices(lead_id,amount_cents,status) VALUES(4,125000,'issued')")
                db.execute("""INSERT INTO invoices(lead_id,amount_cents,status,paid_at)
                              VALUES(12,78500,'paid',strftime('%Y-%m-%dT%H:%M:%SZ','now'))""")
                db.execute("PRAGMA application_id = " + str(ROLE_DATABASE_ID))
            if fresh or migrated:
                db.execute("UPDATE leads SET amount_cents=45000 + ((id * 137934) % 600000) WHERE id<=42")
            if fresh:
                db.execute("""UPDATE leads SET last_activity_at=strftime('%Y-%m-%dT%H:%M:%SZ','now',
                           '-' || CASE WHEN id=1 THEN 12 ELSE (id*7)%16 END || ' days')""")

    def user(self, user_id):
        row = self.db.execute("""
            SELECT u.id,u.username,u.name,u.role,u.team_id,t.name AS team,u.active
            FROM users u LEFT JOIN teams t ON t.id=u.team_id WHERE u.id=?
        """, (user_id,)).fetchone()
        if not row:
            return None
        user = dict(row)
        user["active"] = bool(user["active"])
        return user

    def login(self, body, previous_token):
        fields(body, ("username", "password"))
        username = tidy(body["username"], "Username", 64).lower()
        password = tidy(body["password"], "Password", 160)
        now = time.monotonic()
        while self.failures and self.failures[0] <= now - 60:
            self.failures.popleft()
        if len(self.failures) >= 10:
            return 429, {"error": "Too many attempts. Try again in a minute."}, None
        record = self.db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        salt, expected = (record["salt"], record["password_hash"]) if record else self.dummy_password
        _, provided = password_record(password, salt)
        if not hmac.compare_digest(expected, provided) or not record or not record["active"]:
            self.failures.append(now)
            return 401, {"error": "Check the username and password."}, None
        self.failures.clear()
        for old, (_, expiry) in tuple(self.sessions.items()):
            if expiry <= now or old == previous_token:
                del self.sessions[old]
        token = secrets.token_urlsafe(32)
        self.sessions[token] = (record["id"], now + SESSION_SECONDS)
        user = self.user(record["id"])
        self.audit(user, "login", "Session")
        return 200, {"user": user}, token

    def authenticated(self, token):
        stored = self.sessions.get(token)
        if not stored:
            return None
        user_id, expires = stored
        user = self.user(user_id)
        if not user or not user["active"] or time.monotonic() >= expires:
            self.sessions.pop(token, None)
            return None
        return user

    def audit(self, user, action, target, db=None):
        statement = "INSERT INTO workspace_audit(actor_id,actor_role,action,target) VALUES(?,?,?,?)"
        args = (user["id"], user["role"], action, target)
        if db is not None:
            db.execute(statement, args)
        else:
            with self.transaction() as tx:
                tx.execute(statement, args)

    def revoke(self, user_id):
        for token, (owner, _) in tuple(self.sessions.items()):
            if owner == user_id:
                del self.sessions[token]

    def teams(self):
        return dto(self.db.execute("SELECT id,name FROM teams ORDER BY id"))

    def users(self, workforce=False):
        query = "SELECT id FROM users"
        if workforce:
            query += " WHERE role IN ('sales','sales_manager')"
        return [self.user(row["id"]) for row in self.db.execute(query + " ORDER BY id")]

    @staticmethod
    def lead_scope(actor, alias="l"):
        team = actor["team_id"]
        if actor["role"] == "sales":
            return f"{alias}.team_id=? AND {alias}.owner=?", (team, actor["name"])
        return f"{alias}.team_id=?", (team,)

    def owners(self, actor, *, lead_owner=None):
        if actor["role"] == "sales":
            return [actor["name"]]
        owners = ["Unassigned", *(row["name"] for row in self.db.execute(
            "SELECT name FROM users WHERE team_id=? AND active=1 AND role='sales' ORDER BY name",
            (actor["team_id"],),
        ))]
        if lead_owner and lead_owner not in owners:
            owners.append(lead_owner)
        return owners

    def scoped_dashboard(self, actor):
        where, args = self.lead_scope(actor)
        leads = dto(self.db.execute(f"SELECT l.*, {LEAD_METRICS} FROM leads l WHERE {where} ORDER BY l.id", args))
        for lead in leads:
            lead["stale"] = bool(lead["stale"])
        events = dto(self.db.execute(f"""SELECT e.* FROM events e
            JOIN leads l ON l.id=e.lead_id WHERE {where} ORDER BY e.id DESC LIMIT 40""", args))
        manager = actor["role"] == "sales_manager"
        members = []
        if manager:
            open_tasks = {row["owner"]: row["count"] for row in self.db.execute("""
              SELECT l.owner,COUNT(*) AS count FROM tasks t JOIN leads l ON l.id=t.lead_id
              WHERE l.team_id=? AND t.completed_at IS NULL GROUP BY l.owner
            """, (actor["team_id"],))}
            for row in self.db.execute("SELECT id,name,active FROM users WHERE role='sales' AND team_id=? ORDER BY name",
                                       (actor["team_id"],)):
                assigned = [lead for lead in leads if lead["owner"] == row["name"]]
                members.append({"id": row["id"], "name": row["name"], "active": bool(row["active"]),
                                "assigned_leads": len(assigned), "stale_leads": sum(l["stale"] for l in assigned),
                                "open_followups": open_tasks.get(row["name"], 0)})
        return {"leads": leads, "events": events, "owners": self.owners(actor), "stages": STAGES,
                "can_ingest": manager, "team": actor["team"], "team_members": members}

    def scoped_lead(self, actor, lead_id):
        where, args = self.lead_scope(actor)
        return self.db.execute(f"SELECT l.*, {LEAD_METRICS} FROM leads l WHERE l.id=? AND {where}",
                               (lead_id, *args)).fetchone()

    def lead_action(self, actor, lead_id, method, subpath, body):
        if actor["role"] not in SELLERS:
            return denied()
        record = self.scoped_lead(actor, lead_id)
        if record is None:
            return missing("Lead")
        if method == "GET" and not subpath:
            status, data = self.detail(lead_id)
            data["owners"] = self.owners(actor, lead_owner=record["owner"])
            data["stages"] = STAGES
            data["lead"].update({"stale": bool(record["stale"]), "days_since_activity": record["days_since_activity"]})
            return status, data
        if method != "POST":
            return missing("Endpoint")
        if not subpath:
            if isinstance(body, dict) and "amount_cents" in body:
                fields(body, ("owner", "stage", "amount_cents"))
                amount = body["amount_cents"]
                if type(amount) is not int or not 0 <= amount <= 99_999_999:
                    raise Invalid("amount_cents must be an integer between 0 and 99,999,999.")
                body = {"owner": body["owner"], "stage": body["stage"]}
            else:
                fields(body, ("owner", "stage"))
                amount = None
            if body["owner"] not in self.owners(actor, lead_owner=record["owner"]):
                return denied()
            # Existing invoices remain pinned to a closed-won record.
            if body["stage"] != "Won" and record["stage"] == "Won" and self.db.execute(
                "SELECT 1 FROM invoices WHERE lead_id=?", (lead_id,)
            ).fetchone():
                return 409, {"error": "An invoiced handoff must remain Won."}
            status, data = self.update(lead_id, body, permitted_owners=self.owners(actor, lead_owner=record["owner"]),
                                       amount_cents=amount)
            if status == 200 and data["changed"]:
                self.audit(actor, "lead_updated", f"Lead #{lead_id}")
            return status, data
        if subpath == "/tasks":
            status, data = self.add_task(lead_id, body)
            if status == 201:
                self.audit(actor, "followup_added", f"Lead #{lead_id}")
            return status, data
        task = re.fullmatch(r"/tasks/" + RECORD + "/complete", subpath)
        if task:
            status, data = self.complete_task(lead_id, int(task[1]), body)
            if status == 200 and data["changed"]:
                self.audit(actor, "followup_completed", f"Lead #{lead_id}")
            return status, data
        return missing("Endpoint")

    def admin_data(self):
        entries = dto(self.db.execute("""
          SELECT a.id,u.name AS actor,a.actor_role,a.action,a.target,a.at
          FROM workspace_audit a JOIN users u ON u.id=a.actor_id ORDER BY a.id DESC LIMIT 50
        """))
        return {"users": self.users(), "teams": self.teams(), "roles": ROLES, "audit": entries}

    def role_team(self, role, team):
        if role not in ROLES:
            raise Invalid("Select a supported workspace role.")
        if role in SELLERS:
            if type(team) is not int or not self.db.execute("SELECT 1 FROM teams WHERE id=?", (team,)).fetchone():
                raise Invalid("Sales roles require a valid team.")
        elif team is not None:
            raise Invalid("Central roles do not belong to a sales team.")

    def admin_change(self, actor, key, body):
        fields(body, ("role", "team_id"))
        role, team = body["role"], body["team_id"]
        if key == actor["id"]:
            return 409, {"error": "You cannot change your own role or team."}
        self.role_team(role, team)
        old = self.user(key)
        if not old:
            return missing("User")
        if old["role"] == role and old["team_id"] == team:
            return 200, {"user": old, "changed": False}
        if old["role"] == "sales" and (old["team_id"] != team or role != "sales"):
            # Active deals stay with their original team when the owner changes teams.
            open_records = dto(self.db.execute(
                "SELECT id, company FROM leads WHERE team_id=? AND owner=? AND stage!='Won'",
                (old["team_id"], old["name"]),
            ))
        else:
            open_records = []
        with self.transaction() as db:
            for record in open_records:
                db.execute("UPDATE leads SET owner='Unassigned' WHERE id=?", (record["id"],))
                self.event(db, "owner", f"{record['company']}: {old['name']} → Unassigned.", record["id"])
                self.touch_lead(db, record["id"])
            db.execute("UPDATE users SET role=?,team_id=? WHERE id=?", (role, team, key))
            self.audit(actor, "permissions_updated", f"User #{key}", db)
        self.revoke(key)
        return 200, {"user": self.user(key), "changed": True}

    def admin_add_user(self, actor, body):
        fields(body, ("username", "name", "password", "role", "team_id"))
        username = tidy(body["username"], "Username", 48).lower()
        if not re.fullmatch(r"[a-z][a-z0-9._-]{2,47}", username):
            raise Invalid("Username needs 3–48 lowercase letters, digits, dots, underscores or dashes.")
        name = tidy(body["name"], "Display name", 60)
        if name.casefold() == "unassigned":
            raise Invalid("That display name is reserved.")
        password = tidy(body["password"], "Password", 160)
        if len(password) < 12:
            raise Invalid("Password needs at least 12 characters.")
        role, team = body["role"], body["team_id"]
        self.role_team(role, team)
        try:
            with self.transaction() as db:
                key = db.execute(
                    "INSERT INTO users(username,name,role,team_id,salt,password_hash) VALUES(?,?,?,?,?,?)",
                    (username, name, role, team, *password_record(password)),
                ).lastrowid
                self.audit(actor, "user_created", f"User #{key}", db)
        except sqlite3.IntegrityError:
            return 409, {"error": "Username and display name must be unique."}
        return 201, {"user": self.user(key)}

    def admin_add_team(self, actor, body):
        fields(body, ("name",))
        name = tidy(body["name"], "Team name", 60)
        try:
            with self.transaction() as db:
                key = db.execute("INSERT INTO teams(name) VALUES(?)", (name,)).lastrowid
                self.audit(actor, "team_created", f"Team #{key}", db)
        except sqlite3.IntegrityError:
            return 409, {"error": "That team already exists."}
        return 201, {"team": {"id": key, "name": name}}

    def hr_change(self, actor, key, body):
        fields(body, ("active",))
        active = body["active"]
        if type(active) is not bool:
            raise Invalid("active must be true or false.")
        user = self.user(key)
        if not user or user["role"] not in SELLERS:
            return missing("Staff member")
        if user["active"] == active:
            return 200, {"user": user, "changed": False}
        with self.transaction() as db:
            db.execute("UPDATE users SET active=? WHERE id=?", (int(active), key))
            self.audit(actor, "staff_activated" if active else "staff_deactivated", f"Staff #{key}", db)
        self.revoke(key)
        return 200, {"user": self.user(key), "changed": True}

    def handoffs(self):
        rows = self.db.execute("""
          SELECT l.id AS lead_id,l.company,t.name AS team,l.owner,
                 i.id AS invoice_id,i.amount_cents,i.status,i.paid_at
          FROM leads l JOIN teams t ON t.id=l.team_id LEFT JOIN invoices i ON i.lead_id=l.id
          WHERE l.stage='Won' ORDER BY l.id
        """)
        return [{key: row[key] for key in ("lead_id", "company", "team", "owner")} | {
            "invoice": None if row["invoice_id"] is None else {
                "id": row["invoice_id"], "amount_cents": row["amount_cents"], "status": row["status"],
                "paid_at": row["paid_at"],
            }
        } for row in rows]

    def add_invoice(self, actor, body):
        fields(body, ("lead_id", "amount_cents"))
        lead_id, amount = body["lead_id"], body["amount_cents"]
        if type(lead_id) is not int or not 1 <= lead_id <= 9_999_999_999:
            raise Invalid("Select a closed-won handoff.")
        if type(amount) is not int or not 1 <= amount <= 99_999_999:
            raise Invalid("amount_cents must be an integer between 1 and 99,999,999.")
        with self.transaction() as db:
            if not db.execute("SELECT 1 FROM leads WHERE id=? AND stage='Won'", (lead_id,)).fetchone():
                return missing("Closed-won handoff")
            if db.execute("SELECT 1 FROM invoices WHERE lead_id=?", (lead_id,)).fetchone():
                return 409, {"error": "This handoff already has an invoice."}
            key = db.execute("INSERT INTO invoices(lead_id,amount_cents,status) VALUES(?,?,'issued')",
                             (lead_id, amount)).lastrowid
            self.audit(actor, "invoice_issued", f"Invoice #{key}", db)
        return 201, {"invoice": {"id": key, "amount_cents": amount, "status": "issued", "paid_at": None}}

    def pay_invoice(self, actor, key, body):
        fields(body, ("status",))
        if body["status"] != "paid":
            raise Invalid("Supported invoice transition: issued → paid.")
        with self.transaction() as db:
            row = db.execute("SELECT * FROM invoices WHERE id=?", (key,)).fetchone()
            if not row:
                return missing("Invoice")
            changed = row["status"] != "paid"
            if changed:
                db.execute("""UPDATE invoices SET status='paid',
                   paid_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?""", (key,))
                self.audit(actor, "invoice_marked_paid", f"Invoice #{key}", db)
            return 200, {"changed": changed, "invoice": dict(db.execute("SELECT * FROM invoices WHERE id=?", (key,)).fetchone())}

    @staticmethod
    def percentage(numerator, denominator):
        return round(numerator * 100 / denominator, 1) if denominator else None

    def report(self, actor):
        role = actor["role"]
        rows = []
        if role in (*SELLERS, "business_head"):
            scope = f"{actor['team']} · owned leads" if role == "sales" else (
                f"{actor['team']} team" if role == "sales_manager" else "All sales teams · aggregate only")
            columns = [("team", "Team"), ("leads", "Leads"), ("new", "New"), ("qualified", "Qualified"),
                       ("proposal", "Proposal"), ("won", "Won"), ("open_followups", "Open follow-ups"),
                       ("stale_leads", "Stale leads (7d+)"), ("booked_cents", "Booked (USD cents)"),
                       ("weighted_open_cents", "Weighted forecast (USD cents)"),
                       ("conversion_pct", "Current won share (%)")]
            if role == "business_head":
                columns.extend([("target_cents", "Demo target (USD cents)"),
                                ("booked_vs_target_pct", "Booked vs target (%)")])
            teams = dto(self.db.execute("SELECT id,name,target_cents FROM teams ORDER BY id")) if role == "business_head" else [
                {"id": actor["team_id"], "name": actor["team"]}]
            for team in teams:
                where, args = ("l.team_id=?", (team["id"],)) if role == "business_head" else self.lead_scope(actor)
                leads = dto(self.db.execute(f"SELECT l.stage,l.amount_cents,{LEAD_METRICS} FROM leads l WHERE {where}", args))
                counter = Counter(row["stage"] for row in leads)
                open_tasks = self.db.execute(f"""SELECT COUNT(*) FROM tasks t JOIN leads l ON l.id=t.lead_id
                   WHERE t.completed_at IS NULL AND {where}""", args).fetchone()[0]
                booked = sum(l["amount_cents"] for l in leads if l["stage"] == "Won")
                weighted = (sum(l["amount_cents"] * FORECAST_WEIGHTS[l["stage"]] for l in leads) + 50) // 100
                row = {"team": team["name"], "leads": counter.total(),
                       **{stage.lower(): counter[stage] for stage in STAGES}, "open_followups": open_tasks,
                       "stale_leads": sum(bool(l["stale"]) for l in leads), "booked_cents": booked,
                       "weighted_open_cents": weighted,
                       "conversion_pct": self.percentage(counter["Won"], counter.total())}
                if role == "business_head":
                    row |= {"target_cents": team["target_cents"],
                            "booked_vs_target_pct": self.percentage(booked, team["target_cents"])}
                rows.append(row)
        elif role == "hr":
            scope = "Staff lifecycle · sales workforce only"
            columns = [("team", "Team"), ("active", "Active"), ("inactive", "Inactive")]
            workforce = self.users(workforce=True)
            for team in self.teams():
                staff = [user for user in workforce if user["team_id"] == team["id"]]
                active = sum(u["active"] for u in staff)
                rows.append({"team": team["name"], "active": active, "inactive": len(staff) - active})
        elif role == "accounts":
            scope = "Closed-won handoffs and invoices · USD amounts in cents"
            columns = [("team", "Team"), ("handoffs", "Handoffs"), ("issued", "Issued invoices"),
                       ("paid", "Paid invoices"), ("open_cents", "Outstanding (USD cents)"),
                       ("paid_cents", "Paid (USD cents)")]
            handoffs = self.handoffs()
            for team in self.teams():
                eligible = [row for row in handoffs if row["team"] == team["name"]]
                issued = [row["invoice"] for row in eligible if row["invoice"] and row["invoice"]["status"] == "issued"]
                paid = [row["invoice"] for row in eligible if row["invoice"] and row["invoice"]["status"] == "paid"]
                rows.append({"team": team["name"], "handoffs": len(eligible), "issued": len(issued),
                             "paid": len(paid), "open_cents": sum(i["amount_cents"] for i in issued),
                             "paid_cents": sum(i["amount_cents"] for i in paid)})
        else:
            scope = "Workspace audit · operation counts only"
            columns = [("action", "Action"), ("events", "Events")]
            rows = dto(self.db.execute("SELECT action, COUNT(*) AS events FROM workspace_audit GROUP BY action ORDER BY action"))
        totals = {key: sum(row[key] for row in rows) for key, _ in columns[1:]
                  if key not in ("conversion_pct", "booked_vs_target_pct")}
        if role in (*SELLERS, "business_head"):
            totals["conversion_pct"] = self.percentage(totals["won"], totals["leads"])
        if role == "business_head":
            totals["booked_vs_target_pct"] = self.percentage(totals["booked_cents"], totals["target_cents"])
        return {"role": role, "scope": scope, "columns": [{"key": key, "label": label} for key, label in columns],
                "rows": rows, "totals": totals}

    def route(self, actor, method, path, body=None):
        role = actor["role"]
        if path == "/api/session" and method == "GET":
            return 200, {"user": actor}
        if path == "/api/dashboard" and method == "GET":
            return (200, self.scoped_dashboard(actor)) if role in SELLERS else denied()
        if path == "/api/webhook" and method == "POST":
            if role != "sales_manager":
                return denied()
            status, receipt = self.ingest(body, team_id=actor["team_id"])
            if status == 201:
                self.audit(actor, "delivery_imported", f"Team #{actor['team_id']}")
            return status, receipt
        match = re.fullmatch(r"/api/leads/" + RECORD + r"(/.*)?", path)
        if match:
            return self.lead_action(actor, int(match[1]), method, match[2] or "", body)
        if path in ("/api/report", "/api/report.csv") and method == "GET":
            result = self.report(actor)
            if path.endswith(".csv"):
                out = io.StringIO(newline="")
                writer = csv.writer(out)
                writer.writerow(col["label"] for col in result["columns"])
                for row in result["rows"]:
                    values = []
                    for col in result["columns"]:
                        cell = row[col["key"]]
                        if isinstance(cell, str) and cell.lstrip().startswith(("=", "+", "-", "@")):
                            cell = "'" + cell
                        values.append(cell)
                    writer.writerow(values)
                return 200, out.getvalue().encode(), "text/csv"
            return 200, result
        if path.startswith("/api/admin"):
            if role != "admin":
                return denied()
            if path == "/api/admin" and method == "GET":
                return 200, self.admin_data()
            if path == "/api/admin/users" and method == "POST":
                return self.admin_add_user(actor, body)
            if path == "/api/admin/teams" and method == "POST":
                return self.admin_add_team(actor, body)
            match = re.fullmatch(r"/api/admin/users/" + RECORD, path)
            if match and method == "POST":
                return self.admin_change(actor, int(match[1]), body)
        if path.startswith("/api/hr"):
            if role != "hr":
                return denied()
            if path == "/api/hr" and method == "GET":
                return 200, {"users": self.users(workforce=True), "teams": self.teams()}
            match = re.fullmatch(r"/api/hr/users/" + RECORD, path)
            if match and method == "POST":
                return self.hr_change(actor, int(match[1]), body)
        if path.startswith("/api/accounts"):
            if role != "accounts":
                return denied()
            if path == "/api/accounts" and method == "GET":
                return 200, {"handoffs": self.handoffs(), "currency": "USD"}
            if path == "/api/accounts/invoices" and method == "POST":
                return self.add_invoice(actor, body)
            match = re.fullmatch(r"/api/accounts/invoices/" + RECORD, path)
            if match and method == "POST":
                return self.pay_invoice(actor, int(match[1]), body)
        return missing("Endpoint")


class WorkspaceHandler(Handler):
    server_version = "LeadLedger/3.0"
    assets = {"/": ("workspace.html", "text/html"), "/workspace.html": ("workspace.html", "text/html"),
              "/workspace.css": ("workspace.css", "text/css"), "/workspace.js": ("workspace.js", "text/javascript"),
              "/app.css": ("app.css", "text/css")}

    def token(self):
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
            return cookies[COOKIE_NAME].value if COOKIE_NAME in cookies else None
        except CookieError:
            return None

    @staticmethod
    def cookie(value, age):
        # Loopback HTTP only. Any networked rewrite needs HTTPS and Secure cookies.
        return {"Set-Cookie": f"{COOKIE_NAME}={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}"}

    def do_GET(self):
        if not self.allowed_host():
            return self.respond(*denied())
        path = urlsplit(self.path).path
        if path in self.assets:
            filename, content_type = self.assets[path]
            file = STATIC / filename
            if file.is_file():
                return self.respond(200, file.read_bytes(), content_type)
            return self.respond(*missing("Asset"))
        if not path.startswith("/api/"):
            return self.respond(*missing("Page"))
        store = self.server.store
        with store.lock:
            actor = store.authenticated(self.token())
            if not actor:
                result = (401, {"error": "Sign in to continue."})
            else:
                result = store.route(actor, "GET", path)
        headers = {"Content-Disposition": "attachment; filename=leadledger-report.csv"} if len(result) == 3 else None
        return self.respond(*result, headers=headers)

    def do_POST(self):
        origin = self.headers.get("Origin")
        if not self.allowed_host() or (origin and origin != f"http://{self.headers.get('Host')}"):
            return self.respond(*denied())
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            return self.respond(415, {"error": "Use application/json."})
        size = self.headers.get("Content-Length", "")
        if not size.isascii() or not size.isdecimal() or len(size) > 5 or not 1 <= int(size) <= 16384:
            return self.respond(400, {"error": "Send a JSON body of at most 16 KiB."})
        path = urlsplit(self.path).path
        store = self.server.store
        headers = None
        try:
            body = json.loads(self.rfile.read(int(size)).decode())
            with store.lock:
                token = self.token()
                if path == "/api/login":
                    status, data, new_token = store.login(body, token)
                    result = (status, data)
                    if new_token:
                        headers = self.cookie(new_token, SESSION_SECONDS)
                else:
                    actor = store.authenticated(token)
                    if not actor:
                        result = (401, {"error": "Sign in to continue."})
                    elif path == "/api/logout":
                        fields(body, ())
                        store.sessions.pop(token, None)
                        store.audit(actor, "logout", "Session")
                        headers = self.cookie("", 0)
                        result = (200, {"signed_out": True})
                    else:
                        result = store.route(actor, "POST", path, body)
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            result = (400, {"error": "Invalid JSON."})
        except Invalid as exc:
            result = (422, {"error": str(exc)})
        return self.respond(*result, headers=headers)
