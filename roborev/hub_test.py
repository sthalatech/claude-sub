"""Regression tests: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roborev -p hub_test.py"""

from concurrent.futures import ThreadPoolExecutor
import copy
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest

from hub import DaemonError, Handler, Hub, Server, synthetic_git


KEY = "f" * 64
UUID = "01234567-abcd-abcd-abcd-0123456789ab"
REQUEST = {
    "key": KEY, "repo": "fixture", "revision": "a" * 40,
    "patch": "diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n+new\n",
}
PASS = {"schema_version": 3, "verdict": "pass", "findings": [], "summary": "No issues"}
FINDING = {"severity": "high", "kind": "defect", "confidence": 0.99, "location": None,
           "problem": "Possible data loss", "fix": "Preserve previous values"}
TOKEN = "0" * 64
LOCAL = {"X-Roborev-Local-Token": TOKEN}
PEER = {"X-Exedev-Source-Vm": "fixture-vm"}


class FixtureHub(Hub):
    def __init__(self, path):
        super().__init__(path, "unused", TOKEN.encode())
        self.enqueues = 0
        self.available = True
        self.job_status = "queued"
        self.review = {"job_id": 42, "job": {"uuid": UUID}, "verdict_bool": 1,
                       "structured_output": copy.deepcopy(PASS)}

    def daemon(self, path, body=None):
        if not self.available:
            raise DaemonError("fixture daemon down")
        if path == "/api/ping":
            return {"ok": True}
        if path == "/api/enqueue":
            self.enqueues += 1
            self.payload = body
            return {"id": 42, "uuid": UUID}
        if path.startswith("/api/jobs?"):
            return {"jobs": [{"id": 42, "uuid": UUID, "status": self.job_status}]}
        if path == "/api/review?job_id=42":
            return self.review
        raise AssertionError(path)


class HubTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.state = Path(self.temp.name)
        self.hub = FixtureHub(self.state)
        self.server = Server(("127.0.0.1", 0), Handler)
        self.server.hub = self.hub
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .02})
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.temp.cleanup()

    def request(self, method, path, payload=None, auth=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, None if payload is None else json.dumps(payload),
                         {"Content-Type": "application/json", **(auth or {})})
            with conn.getresponse() as response:
                return response.status, json.load(response)
        finally:
            conn.close()

    def post(self, payload=REQUEST, auth=LOCAL):
        return self.request("POST", "/v1/reviews", payload, auth)

    def poll(self, auth=LOCAL):
        return self.request("GET", "/v1/reviews/" + KEY, auth=auth)

    def test_auth_and_actor_scoping(self):
        self.assertEqual(self.request("GET", "/healthz")[0], 401)
        self.assertEqual(self.request("GET", "/healthz", auth=LOCAL)[0], 200)
        self.assertEqual(self.request("GET", "/healthz", auth=PEER)[0], 200)
        self.assertEqual(self.post(auth={})[0], 401)
        self.assertEqual(self.post(auth={"X-Roborev-Local-Token": "bad"})[0], 401)
        self.assertEqual(self.post(auth=LOCAL)[0], 202)
        self.assertEqual(self.poll(auth=PEER)[0], 404)
        self.assertEqual(self.post(auth=PEER)[0], 202)

    def test_concurrent_idempotency_conflict_and_restart(self):
        with ThreadPoolExecutor(max_workers=8) as workers:
            replies = list(workers.map(lambda _: self.post(), range(12)))
        self.assertEqual(sum(code == 202 for code, _ in replies), 1)
        self.assertEqual(self.hub.enqueues, 1)
        self.assertEqual(self.post({**REQUEST, "repo": "changed"})[0], 409)
        self.assertNotEqual(self.hub.payload["git_ref"], self.hub.ref)
        self.assertNotEqual(self.hub.payload["git_ref"], REQUEST["revision"])
        self.assertEqual(self.hub.payload["panel"], "none")
        self.hub = self.server.hub = FixtureHub(self.state)
        self.assertEqual(self.post()[1]["job_id"], 42)
        self.assertEqual(self.hub.enqueues, 0)

    def test_titles_use_authenticated_vm_repo_and_description(self):
        def native_ref_and_subject():
            ref = self.hub.payload["git_ref"]
            self.assertEqual(synthetic_git(self.hub.repo, "ls-tree", ref), "")
            return ref, synthetic_git(self.hub.repo, "show", "-s", "--format=%s", ref)

        request = {**REQUEST, "description": "Fix \t pricing\u202e"}
        self.assertEqual(self.post(request, PEER)[0], 202)
        first, title = native_ref_and_subject()
        self.assertEqual(title, "fixture-vm - fixture - Fix pricing")
        self.assertEqual(self.post(REQUEST, PEER)[0], 200)  # retry during a client upgrade
        self.assertEqual(self.hub.enqueues, 1)
        self.assertEqual(self.post({**REQUEST, "key": "e" * 64}, PEER)[0], 202)
        second, title = native_ref_and_subject()
        self.assertNotEqual(first, second)
        self.assertEqual(title, "fixture-vm - fixture - Update x (aaaaaaaa)")

    def test_rejects_invalid_input_without_enqueue(self):
        self.assertEqual(self.post({**REQUEST, "key": "g" * 64})[0], 400)
        self.assertEqual(self.post({**REQUEST, "revision": "abc"})[0], 400)
        self.assertEqual(self.post({**REQUEST, "patch": "not a diff"})[0], 400)
        self.assertEqual(self.post({**REQUEST, "description": ["wrong type"]})[0], 400)
        self.assertEqual(self.post({**REQUEST, "patch": REQUEST["patch"] + "x" * 262145})[0], 413)
        self.assertEqual(self.hub.enqueues, 0)

    def test_running_and_pass(self):
        self.post()
        self.hub.job_status = "running"
        self.assertEqual(self.poll()[1]["status"], "running")
        self.hub.job_status = "done"
        self.assertEqual(self.poll()[1]["status"], "pass")
        self.hub.available = False
        self.assertEqual(self.poll()[1]["status"], "pass")  # persisted final result

    def test_fail_with_daemon_normalized_finding(self):
        self.post()
        self.hub.job_status = "done"
        self.hub.review["structured_output"].update(verdict="fail", findings=[FINDING])
        self.hub.review["verdict_bool"] = 0
        result = self.poll()[1]
        self.assertEqual(result["status"], "fail")
        self.assertIn("[HIGH] Possible data loss", result["findings"])

    def test_malformed_review_is_error_never_pass(self):
        self.post()
        self.hub.job_status = "done"
        self.hub.review["structured_output"]["findings"] = [FINDING]
        self.assertEqual(self.poll()[1]["status"], "error")

    def test_unable_to_review_never_pass(self):
        self.post()
        self.hub.job_status = "done"
        self.hub.review["structured_output"]["verdict"] = "unable_to_review"
        self.assertEqual(self.poll()[1]["status"], "error")

    def test_unavailable_then_native_failure(self):
        self.hub.available = False
        self.assertEqual(self.post()[0], 503)
        self.assertEqual(self.hub.enqueues, 0)
        self.hub.available = True
        self.assertEqual(self.post()[0], 202)
        self.hub.job_status = "failed"
        self.assertEqual(self.poll()[1]["status"], "error")


if __name__ == "__main__":
    unittest.main()
