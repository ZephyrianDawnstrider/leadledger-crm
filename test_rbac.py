"""HTTP acceptance tests for permissions, session isolation and role workflows."""
import copy
import csv
import io
import json
import tempfile
import threading
import unittest
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app import create_server
from rbac import COOKIE_NAME, DEMO_PASSWORD, WorkspaceStore
from test_app import DEMO


class WorkspaceHttpTest(unittest.TestCase):
    def setUp(self):
        self.server = create_server(0, ":memory:", role_mode=True)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .02})
        self.thread.start()
        self.addCleanup(self.finish)

    def finish(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.server.store.db.close()

    def fetch(self, path, payload=None, cookie=None, headers=None):
        with_headers = {**(headers or {})}
        if payload is not None:
            with_headers.setdefault("Content-Type", "application/json")
        if cookie:
            with_headers["Cookie"] = cookie
        body = json.dumps(payload).encode() if payload is not None else None
        req = Request(self.url + path, body, with_headers)
        try:
            response = urlopen(req, timeout=3)
        except HTTPError as exc:
            response = exc
        with response as res:
            raw = res.read().decode()
            parsed = json.loads(raw) if res.headers.get_content_type() == "application/json" else raw
            return res.code, parsed, res.headers

    def login(self, name, password=DEMO_PASSWORD, previous=None):
        status, data, headers = self.fetch("/api/login", {"username": name, "password": password}, previous)
        self.assertEqual(status, 200)
        cookie = SimpleCookie()
        cookie.load(headers["Set-Cookie"])
        entry = cookie[COOKIE_NAME]
        self.assertTrue(entry["httponly"])
        self.assertEqual(entry["samesite"], "Strict")
        self.assertEqual(entry["path"], "/")
        self.assertEqual(headers["Cache-Control"], "no-store")
        return entry.OutputString().split(";")[0], data["user"]

    def test_anonymous_guard_cookie_isolation_and_logout(self):
        for path in ("/api/session", "/api/dashboard", "/api/leads/1", "/api/report", "/api/report.csv",
                     "/api/admin", "/api/hr", "/api/accounts"):
            self.assertEqual(self.fetch(path)[0], 401, path)
        self.assertEqual(self.fetch("/api/leads/1", {"stage": "Won", "owner": "Avery"})[0], 401)
        self.assertEqual(self.fetch("/api/login", {"username": "avery", "password": "wrong-password"})[0], 401)
        one, _ = self.login("avery")
        two, _ = self.login("avery")
        self.assertNotEqual(one, two)
        logout = self.fetch("/api/logout", {}, one)
        self.assertEqual(logout[0], 200)
        self.assertIn("Max-Age=0", logout[2]["Set-Cookie"])
        self.assertEqual(self.fetch("/api/session", cookie=one)[0], 401)
        self.assertEqual(self.fetch("/api/session", cookie=two)[0], 200)
        rotated, _ = self.login("casey", previous=two)
        self.assertEqual(self.fetch("/api/session", cookie=two)[0], 401)
        self.assertEqual(self.fetch("/api/session", cookie=rotated)[1]["user"]["username"], "casey")

    def test_rep_sees_only_own_records_and_cannot_reassign(self):
        cookie, actor = self.login("avery")
        data = self.fetch("/api/dashboard", cookie=cookie)[1]
        self.assertGreater(len(data["leads"]), 2)
        self.assertTrue(all(l["owner"] == actor["name"] and l["team_id"] == actor["team_id"] for l in data["leads"]))
        self.assertFalse(data["can_ingest"])
        self.assertEqual(self.fetch("/api/leads/3", cookie=cookie)[0], 404)
        self.assertEqual(self.fetch("/api/leads/4/tasks", {"title": "Forbidden"}, cookie)[0], 404)
        self.assertEqual(self.fetch("/api/webhook", DEMO, cookie)[0], 403)
        self.assertEqual(self.fetch("/api/leads/1", {"owner": "Casey", "stage": "Proposal"}, cookie)[0], 403)
        self.assertEqual(self.fetch("/api/leads/1", {"owner": "Avery", "stage": "Proposal"}, cookie)[0], 200)
        self.assertEqual(self.fetch("/api/leads/1", cookie=cookie)[1]["lead"]["stage"], "Proposal")
        self.assertEqual(self.fetch("/api/leads/1/tasks", {"title": "Send sample pricing"}, cookie)[0], 201)

    def test_manager_ingest_dedup_and_delivery_ids_are_team_scoped(self):
        north, actor = self.login("morgan")
        south, _ = self.login("priya")
        report = self.fetch("/api/dashboard", cookie=north)[1]
        self.assertTrue(report["can_ingest"])
        self.assertGreater(len(report["leads"]), 10)
        self.assertTrue(all(l["team_id"] == actor["team_id"] for l in report["leads"]))
        self.assertEqual(self.fetch("/api/leads/4", cookie=north)[0], 404)
        status, result, _ = self.fetch("/api/webhook", DEMO, north)
        self.assertEqual((status, result["created"], result["duplicates"]), (201, 1, 1))
        self.assertTrue(self.fetch("/api/webhook", DEMO, north)[1]["replayed"])
        status, result, _ = self.fetch("/api/webhook", DEMO, south)
        self.assertEqual((status, result["created"], result["duplicates"]), (201, 2, 0))
        self.assertEqual(self.fetch("/api/leads/43", cookie=south)[0], 404)
        self.assertEqual(self.fetch("/api/leads/43", {"owner": "Riley", "stage": "Qualified"}, north)[0], 403)
        self.assertEqual(self.fetch("/api/leads/43", {"owner": "Casey", "stage": "Qualified"}, north)[0], 200)
        self.assertEqual(self.fetch("/api/leads/43", cookie=north)[1]["lead"]["owner"], "Casey")
        bad_replay = copy.deepcopy(DEMO)
        bad_replay["leads"][1]["company"] = "Different Demo"
        self.assertEqual(self.fetch("/api/webhook", bad_replay, north)[0], 409)

    def test_head_sees_aggregate_only_and_neither_raw_records_nor_writes(self):
        director, _ = self.login("director")
        report = self.fetch("/api/report", cookie=director)[1]
        self.assertEqual({r["team"] for r in report["rows"]}, {"North", "South"})
        self.assertEqual(report["totals"]["leads"], 42)
        self.assertEqual(self.fetch("/api/dashboard", cookie=director)[0], 403)
        self.assertEqual(self.fetch("/api/leads/1", cookie=director)[0], 403)
        self.assertEqual(self.fetch("/api/leads/1", {"owner": "Avery", "stage": "Won"}, director)[0], 403)
        status, content, headers = self.fetch("/api/report.csv", cookie=director)
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertEqual({row["Team"] for row in csv.DictReader(io.StringIO(content))}, {"North", "South"})
        self.assertNotIn("Harborlight", content)
        rep, _ = self.login("avery")
        self.assertEqual({row["team"] for row in self.fetch("/api/report", cookie=rep)[1]["rows"]}, {"North"})

    def test_admin_controls_permissions_not_role_private_data(self):
        admin, actor = self.login("admin")
        rep, _ = self.login("avery")
        self.assertEqual(self.fetch("/api/accounts", cookie=admin)[0], 403)
        self.assertEqual(self.fetch("/api/hr", cookie=admin)[0], 403)
        self.assertEqual(self.fetch("/api/leads/1", cookie=admin)[0], 403)
        status, data, _ = self.fetch("/api/admin", cookie=admin)
        self.assertEqual(status, 200)
        self.assertEqual(len(data["users"]), 10)
        self.assertNotIn("password", json.dumps(data))
        self.assertEqual(self.fetch(f"/api/admin/users/{actor['id']}", {"role": "hr", "team_id": None}, admin)[0], 409)
        self.assertEqual(self.fetch("/api/admin/teams", {"name": "West"}, admin)[0], 201)
        self.assertEqual(self.fetch("/api/admin/teams", {"name": "west"}, admin)[0], 409)
        self.assertEqual(self.fetch("/api/admin/users/1", {"role": "sales", "team_id": 2}, admin)[0], 200)
        self.assertEqual(self.fetch("/api/session", cookie=rep)[0], 401)
        north, _ = self.login("morgan")
        self.assertEqual(self.fetch("/api/leads/1", cookie=north)[1]["lead"]["owner"], "Unassigned")
        self.assertEqual(self.fetch("/api/admin/users", {
            "username": "sky", "name": "Sky", "password": "isolated-demo-password", "role": "sales", "team_id": 2
        }, admin)[0], 201)
        new, employee = self.login("sky", "isolated-demo-password")
        self.assertEqual(employee["team"], "South")
        self.assertEqual(self.fetch("/api/dashboard", cookie=new)[1]["leads"], [])

    def test_hr_staff_lifecycle_revokes_sessions_without_data_privileges(self):
        hr, _ = self.login("hr")
        rep, _ = self.login("casey")
        self.assertEqual(len(self.fetch("/api/hr", cookie=hr)[1]["users"]), 6)
        for path in ("/api/admin", "/api/accounts", "/api/dashboard", "/api/leads/3"):
            self.assertEqual(self.fetch(path, cookie=hr)[0], 403)
        self.assertEqual(self.fetch("/api/hr/users/8", {"active": False}, hr)[0], 404)
        self.assertEqual(self.fetch("/api/hr/users/2", {"active": False}, hr)[0], 200)
        self.assertEqual(self.fetch("/api/session", cookie=rep)[0], 401)
        self.assertEqual(self.fetch("/api/login", {"username": "casey", "password": DEMO_PASSWORD})[0], 401)
        report = self.fetch("/api/report", cookie=hr)[1]
        self.assertEqual(report["totals"], {"active": 5, "inactive": 1})
        self.assertEqual(self.fetch("/api/hr/users/2", {"active": True}, hr)[0], 200)
        self.login("casey")

    def test_accounts_handoff_only_and_invoice_state_integrity(self):
        accounts, _ = self.login("accounts")
        manager, _ = self.login("morgan")
        self.assertEqual(self.fetch("/api/dashboard", cookie=accounts)[0], 403)
        self.assertEqual(self.fetch("/api/leads/1", cookie=accounts)[0], 403)
        self.assertEqual(self.fetch("/api/accounts", cookie=manager)[0], 403)
        self.assertEqual(self.fetch("/api/accounts/invoices", {"lead_id": 1, "amount_cents": 10000}, accounts)[0], 404)
        self.assertEqual(self.fetch("/api/leads/1", {"stage": "Won", "owner": "Avery"}, manager)[0], 200)
        handoff = next(item for item in self.fetch("/api/accounts", cookie=accounts)[1]["handoffs"] if item["lead_id"] == 1)
        self.assertEqual(handoff["company"], "Harborlight Studio")
        self.assertNotIn("email", handoff)
        self.assertIsNone(handoff["invoice"])
        status, data, _ = self.fetch("/api/accounts/invoices", {"lead_id": 1, "amount_cents": 10000}, accounts)
        self.assertEqual(status, 201)
        key = data["invoice"]["id"]
        self.assertEqual(self.fetch("/api/accounts/invoices", {"lead_id": 1, "amount_cents": 999}, accounts)[0], 409)
        self.assertEqual(self.fetch(f"/api/accounts/invoices/{key}", {"status": "paid"}, accounts)[0], 200)
        self.assertFalse(self.fetch(f"/api/accounts/invoices/{key}", {"status": "paid"}, accounts)[1]["changed"])
        self.assertEqual(self.fetch("/api/leads/1", {"stage": "Proposal", "owner": "Avery"}, manager)[0], 409)
        self.assertGreaterEqual(self.fetch("/api/report", cookie=accounts)[1]["totals"]["paid_cents"], 10000)

    def test_staleness_reflects_real_lead_activity_and_manager_team_scope(self):
        actor, _ = self.login("avery")
        north, _ = self.login("morgan")
        before = self.fetch("/api/leads/1", cookie=actor)[1]["lead"]
        self.assertTrue(before["stale"])
        self.assertGreaterEqual(before["days_since_activity"], 7)
        team_data = self.fetch("/api/dashboard", cookie=north)[1]["team_members"]
        self.assertEqual({rep["name"] for rep in team_data}, {"Avery", "Casey"})
        before_stale = next(rep["stale_leads"] for rep in team_data if rep["name"] == "Avery")
        self.assertGreater(before_stale, 0)
        self.assertEqual(self.fetch("/api/leads/1/tasks", {"title": "Review proposal"}, actor)[0], 201)
        after = self.fetch("/api/leads/1", cookie=actor)[1]["lead"]
        self.assertFalse(after["stale"])
        self.assertEqual(after["days_since_activity"], 0)
        self.assertGreater(after["last_activity_at"], before["last_activity_at"])
        team_data = self.fetch("/api/dashboard", cookie=north)[1]["team_members"]
        self.assertEqual(next(rep["stale_leads"] for rep in team_data if rep["name"] == "Avery"), before_stale - 1)

    def test_booked_forecast_target_and_paid_are_distinct_scoped_amounts(self):
        head, _ = self.login("director")
        north, _ = self.login("morgan")
        accounts, _ = self.login("accounts")
        paid_before = self.fetch("/api/report", cookie=accounts)[1]["totals"]["paid_cents"]
        self.assertEqual(paid_before, 78500)
        head_before = self.fetch("/api/report", cookie=head)[1]
        self.assertEqual(head_before["totals"]["target_cents"], 1830000)
        self.assertEqual(head_before["totals"]["conversion_pct"], round(head_before["totals"]["won"] / 42 * 100, 1))
        north_data = self.fetch("/api/dashboard", cookie=north)[1]["leads"]
        weights = {"New": 10, "Qualified": 35, "Proposal": 70, "Won": 0}
        computed = (sum(l["amount_cents"] * weights[l["stage"]] for l in north_data) + 50) // 100
        north_before = next(row for row in head_before["rows"] if row["team"] == "North")
        self.assertEqual(north_before["weighted_open_cents"], computed)
        self.assertEqual(self.fetch("/api/leads/1", {"stage": "Won", "owner": "Avery", "amount_cents": True}, north)[0], 422)
        self.assertEqual(self.fetch("/api/leads/1", {"stage": "Won", "owner": "Avery", "amount_cents": 39750}, north)[0], 200)
        head_after = self.fetch("/api/report", cookie=head)[1]
        north_after = next(row for row in head_after["rows"] if row["team"] == "North")
        self.assertEqual(north_after["booked_cents"], north_before["booked_cents"] + 39750)
        self.assertEqual(north_after["target_cents"], 950000)
        self.assertEqual(head_after["totals"]["booked_vs_target_pct"],
                         round(head_after["totals"]["booked_cents"] / 1830000 * 100, 1))
        self.assertNotIn("paid_cents", head_after["totals"])
        self.assertEqual(self.fetch("/api/report", cookie=accounts)[1]["totals"]["paid_cents"], paid_before)
        sales_report = self.fetch("/api/report", cookie=north)[1]
        self.assertNotIn("target_cents", sales_report["totals"])

    def test_workspace_post_checks_origin_and_expired_session(self):
        self.assertEqual(self.fetch("/api/login", {"username": "avery", "password": DEMO_PASSWORD},
                                    headers={"Origin":"https://elsewhere.example"})[0], 403)
        session, _ = self.login("avery")
        token = session.split("=", 1)[1]
        with self.server.store.lock:
            saved = self.server.store.sessions[token]
            self.server.store.sessions[token] = (saved[0], 0)
        self.assertEqual(self.fetch("/api/session", cookie=session)[0], 401)


class WorkspaceSeparationTest(unittest.TestCase):
    def test_role_state_reopens_but_cannot_open_in_legacy_mode(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "workspace.sqlite"
            Store = WorkspaceStore(path)
            Store.db.close()
            reopened = WorkspaceStore(path)
            self.assertEqual(len(reopened.users()), 10)
            reopened.db.close()
            with self.assertRaisesRegex(ValueError, "role workspace"):
                create_server(0, path)

    def test_role_mode_rejects_legacy_database(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "legacy.sqlite"
            server = create_server(0, path)
            server.server_close()
            server.store.db.close()
            with self.assertRaisesRegex(ValueError, "legacy state"):
                WorkspaceStore(path)


if __name__ == "__main__":
    unittest.main()
