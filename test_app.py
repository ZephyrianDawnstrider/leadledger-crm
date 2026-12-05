"""Tests for the documented local HTTP entry point and database invariants."""
import concurrent.futures
import copy
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app import Store, create_server


DEMO = {
    "delivery_id": "DEMO-0084",
    "leads": [
        {"company": "Harborlight Studio", "contact": "Nora Chen", "email": " NORA@HARBORLIGHT.EXAMPLE "},
        {"company": "Blueglass Ceramics", "contact": "Riley Shah", "email": "riley@blueglass.example"},
    ],
}


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.server = create_server(0, ":memory:")
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.worker = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.03})
        self.worker.start()
        self.addCleanup(self.finish_server)

    def finish_server(self):
        self.server.shutdown()
        self.worker.join()
        self.server.server_close()
        self.server.store.db.close()

    def fetch(self, path, data=None, headers=None):
        final_headers = {"Content-Type": "application/json", **(headers or {})} if data is not None else (headers or {})
        req = Request(self.base + path, json.dumps(data).encode() if data is not None else None, final_headers)
        try:
            with urlopen(req, timeout=3) as res:
                data = res.read()
                return res.status, json.loads(data) if res.headers.get_content_type() == "application/json" else data
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def dashboard(self):
        code, dashboard = self.fetch("/api/dashboard")
        self.assertEqual(code, 200)
        return dashboard

    def test_home_and_seed_load(self):
        code, home = self.fetch("/")
        self.assertEqual(code, 200)
        self.assertIn(b"Lead operations", home)
        self.assertEqual(self.fetch("/app.js")[0], 200)
        self.assertEqual(self.fetch("/app.css")[0], 200)
        data = self.dashboard()
        self.assertEqual(len(data["leads"]), 6)
        self.assertEqual(len(data["events"]), 1)

    def test_normalized_dedup_and_replay_no_new_audit_events(self):
        status, first = self.fetch("/api/webhook", DEMO)
        self.assertEqual((status, first["created"], first["duplicates"], first["replayed"]), (201, 1, 1, False))
        after = self.dashboard()
        self.assertEqual(len(after["leads"]), 7)
        self.assertEqual(len(after["events"]), 3)
        delta = copy.deepcopy(DEMO)
        delta["leads"][0]["email"] = "nora@harborlight.example"
        status, replay = self.fetch("/api/webhook", delta)
        self.assertEqual((status, replay["replayed"]), (200, True))
        self.assertEqual(self.dashboard(), after)

    def test_existing_contact_never_overwritten_by_feed(self):
        changed = copy.deepcopy(DEMO)
        changed["leads"][0]["company"] = "Replacement Name"
        self.fetch("/api/webhook", changed)
        row = next(lead for lead in self.dashboard()["leads"] if lead["email"] == "nora@harborlight.example")
        self.assertEqual((row["company"], row["owner"]), ("Harborlight Studio", "Avery"))

    def test_reused_delivery_id_with_different_payload_conflicts(self):
        self.fetch("/api/webhook", DEMO)
        after = self.dashboard()
        changed = copy.deepcopy(DEMO)
        changed["leads"][0]["company"] = "Different Company"
        self.assertEqual(self.fetch("/api/webhook", changed)[0], 409)
        self.assertEqual(self.dashboard(), after)

    def test_invalid_row_is_atomic(self):
        changed = copy.deepcopy(DEMO)
        changed["leads"][0] = changed["leads"][1].copy()
        changed["leads"][1]["email"] = "not-an-email"
        self.assertEqual(self.fetch("/api/webhook", changed)[0], 422)
        self.assertEqual(len(self.dashboard()["leads"]), 6)
        self.assertEqual(self.fetch("/api/webhook", DEMO)[0], 201)

    def test_updates_audit_both_fields_and_noop_does_not_write(self):
        upd = {"stage": "Proposal", "owner": "Avery"}
        code, result = self.fetch("/api/leads/2", upd)
        self.assertEqual((code, result["changed"]), (200, True))
        snapshot = self.dashboard()
        self.assertEqual(
            [(e["kind"], e["lead_id"]) for e in snapshot["events"][:2]], [("stage", 2), ("owner", 2)]
        )
        self.assertEqual(snapshot["leads"][1]["stage"], "Proposal")
        self.assertEqual(snapshot["leads"][1]["owner"], "Avery")
        code, result = self.fetch("/api/leads/2", upd)
        self.assertEqual((code, result["changed"]), (200, False))
        self.assertEqual(self.dashboard(), snapshot)

    def test_rejects_invalid_update_and_unknown_lead(self):
        self.assertEqual(self.fetch("/api/leads/1", {"stage": "Unrecognized", "owner": "Avery"})[0], 422)
        self.assertEqual(self.fetch("/api/leads/999", {"stage": "Won", "owner": "Casey"})[0], 404)
        self.assertEqual(len(self.dashboard()["events"]), 1)

    def test_posts_require_json_and_same_origin(self):
        self.assertEqual(self.fetch("/api/webhook", DEMO, {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.fetch("/api/webhook", DEMO, {"Origin": "https://foreign.example"})[0], 403)
        self.assertEqual(self.fetch("/", headers={"Host": "wrong.example"})[0], 403)
        self.assertEqual(self.fetch("/api/webhook", DEMO, {"Origin": self.base})[0], 201)

    def test_concurrent_retries_create_once(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            codes = sorted(pool.map(lambda _: self.fetch("/api/webhook", DEMO)[0], range(4)))
        self.assertEqual(codes, [200, 200, 200, 201])
        self.assertEqual(len(self.dashboard()["events"]), 3)


    def test_detail_and_import_audit_are_lead_scoped(self):
        status, _ = self.fetch("/api/leads/99")
        self.assertEqual(status, 404)
        self.fetch("/api/webhook", DEMO)
        status, record = self.fetch("/api/leads/7")
        self.assertEqual(status, 200)
        self.assertEqual(record["lead"]["company"], "Blueglass Ceramics")
        self.assertEqual(record["tasks"], [])
        self.assertEqual([event["kind"] for event in record["events"]], ["lead_added"])
        self.assertTrue(all(event["lead_id"] == 7 for event in record["events"]))
        self.assertEqual(self.fetch("/api/leads/1")[1]["events"], [])

    def test_task_lifecycle_is_audited_and_completion_is_idempotent(self):
        status, first = self.fetch("/api/leads/1/tasks", {"title": "  Send sample pricing  "})
        self.assertEqual(status, 201)
        task_id = first["id"]
        record = self.fetch("/api/leads/1")[1]
        self.assertEqual(record["tasks"][0]["title"], "Send sample pricing")
        self.assertIsNone(record["tasks"][0]["completed_at"])
        self.assertEqual(record["events"][0]["kind"], "task_created")
        status, result = self.fetch(f"/api/leads/1/tasks/{task_id}/complete", {})
        self.assertEqual((status, result["changed"]), (200, True))
        record = self.fetch("/api/leads/1")[1]
        self.assertIsNotNone(record["tasks"][0]["completed_at"])
        self.assertEqual([event["kind"] for event in record["events"]], ["task_completed", "task_created"])
        status, result = self.fetch(f"/api/leads/1/tasks/{task_id}/complete", {})
        self.assertEqual((status, result["changed"]), (200, False))
        self.assertEqual(self.fetch("/api/leads/1")[1], record)

    def test_task_validation_and_lead_ownership(self):
        self.assertEqual(self.fetch("/api/leads/99/tasks", {"title": "Follow up"})[0], 404)
        self.assertEqual(self.fetch("/api/leads/1/tasks", {"title": "   "})[0], 422)
        self.assertEqual(self.fetch("/api/leads/1/tasks", {"title": "x" * 121})[0], 422)
        task_id = self.fetch("/api/leads/1/tasks", {"title": "Follow up"})[1]["id"]
        self.assertEqual(self.fetch(f"/api/leads/2/tasks/{task_id}/complete", {})[0], 404)
        self.assertIsNone(self.fetch("/api/leads/1")[1]["tasks"][0]["completed_at"])
        self.assertEqual(self.fetch("/api/leads/2")[1]["tasks"], [])


class PersistenceTest(unittest.TestCase):
    def test_reopen_preserves_receipts_and_does_not_reseed(self):
        with tempfile.TemporaryDirectory() as temp:
            filename = Path(temp) / "test.sqlite"
            first = Store(filename)
            self.assertEqual(first.ingest(DEMO)[0], 201)
            first.db.close()
            second = Store(filename)
            self.addCleanup(second.db.close)
            self.assertEqual(second.ingest(DEMO)[0], 200)
            self.assertEqual(len(second.snapshot()["leads"]), 7)
            self.assertEqual(len(second.snapshot()["events"]), 3)


    def test_followups_survive_reopen(self):
        with tempfile.TemporaryDirectory() as temp:
            filename = Path(temp) / "tasks.sqlite"
            first = Store(filename)
            status, values = first.add_task(2, {"title": "Send portfolio"})
            self.assertEqual(status, 201)
            first.complete_task(2, values["id"], {})
            first.db.close()
            second = Store(filename)
            try:
                _, detail = second.detail(2)
                self.assertIsNotNone(detail["tasks"][0]["completed_at"])
                self.assertEqual(detail["tasks"][0]["title"], "Send portfolio")
                self.assertEqual([e["kind"] for e in detail["events"]], ["task_completed", "task_created"])
            finally:
                second.db.close()

    def test_expanded_demo_is_opt_in_and_seeds_only_once(self):
        with tempfile.TemporaryDirectory() as temp:
            filename = Path(temp) / "expanded.sqlite"
            first = Store(filename, expanded_demo=True)
            snapshot = first.snapshot()
            self.assertEqual(len(snapshot["leads"]), 42)
            self.assertEqual({lead["stage"] for lead in snapshot["leads"]}, {"New", "Qualified", "Proposal", "Won"})
            self.assertEqual(len({lead["email"] for lead in snapshot["leads"]}), 42)
            self.assertEqual(first.detail(3)[1]["tasks"][0]["title"], "Confirm sample delivery address")
            first.db.close()
            second = Store(filename, expanded_demo=True)
            try:
                self.assertEqual(second.snapshot(), snapshot)
                status, result = second.ingest(DEMO)
                self.assertEqual((status, result["created"], result["duplicates"]), (201, 1, 1))
                self.assertEqual(len(second.snapshot()["leads"]), 43)
            finally:
                second.db.close()


if __name__ == "__main__":
    unittest.main()
