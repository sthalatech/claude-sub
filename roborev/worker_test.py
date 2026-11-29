"""Run with python3 -m unittest discover -s roborev -p worker_test.py."""

from contextlib import contextmanager, redirect_stdout
import http.server
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import worker


@contextmanager
def cwd(path):
    old = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.state = self.root / "state"
        self.patch_env = patch.dict(os.environ, {"ROBOREV_STATE_DIR": str(self.state)})
        self.patch_env.start()
        self.addCleanup(self.patch_env.stop)
        self.git("init", "-q", "--initial-branch=main", "--template=")
        self.git("config", "user.name", "Worker Test")
        self.git("config", "user.email", "test@example.invalid")
        (self.repo / "code.txt").write_text("baseline\n")
        self.git("add", "--", "code.txt")
        self.git("commit", "-qm", "Base")
        self.base = self.git("rev-parse", "HEAD")
        (self.repo / "code.txt").write_text("introduced\n")
        self.git("commit", "-qam", "Introduce a concern")
        self.orig = self.git("rev-parse", "HEAD")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def enqueue(self, revision):
        with cwd(self.repo):
            worker.enqueue(revision)
        return next((self.state / "jobs").glob("*.json"))

    def advance(self, path, count=1):
        # Scheduler reload contents from disk on every tick, even between operations.
        with patch.object(worker, "POLL", 0):
            for _ in range(count):
                worker.iterate(self.state)
        return json.loads(path.read_bytes())

    def checkout(self, job):
        return self.state / "worktrees" / job["id"]

    def test_fix_rereview_and_publish_using_mock_http_and_shelley(self):
        requests = []
        secret = "test-local-token"

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                review = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(("POST", self.path, review, self.headers.get("X-Roborev-Local-Token")))
                self.send_result("queued", len(requests))

            def do_GET(self):
                requests.append(("GET", self.path, None, self.headers.get("X-Roborev-Local-Token")))
                self.send_result("fail" if len(requests) == 2 else "pass", len(requests) - 1)

            def send_result(self, status, jid):
                payload = json.dumps(dict(status=status, findings="Missing defensive guard", job_id=jid)).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}"
            url_file = self.root / "url"
            token_file = self.root / "token"
            url_file.write_text(url)
            token_file.write_text(secret)
            proposal = "```diff\ndiff --git a/code.txt b/code.txt\n--- a/code.txt\n+++ b/code.txt\n@@ -1 +1 @@\n-introduced\n+fixed\n```"
            path = self.enqueue(self.orig)
            self.enqueue(self.orig)  # duplicate event, no duplicate job
            (self.repo / "code.txt").write_text("user uncommitted work\n")
            try:
                with (patch.object(worker, "LOCAL_URL", url), patch.object(worker, "URL_FILE", url_file),
                      patch.object(worker, "TOKEN_FILE", token_file), patch.object(worker, "shelley") as model):
                    model.side_effect = [
                        b'{"conversation_id":"mock-id"}',
                        b'{"type":"agent","end_of_turn":false}\n',
                        json.dumps(dict(type="agent", end_of_turn=True, text=proposal)).encode(),
                    ]
                    wait = self.advance(path, 4)
                    self.assertEqual(wait["phase"], "fix_wait")
                    self.assertEqual(wait["conversation"], "mock-id")
                    self.assertEqual(self.advance(path)["phase"], "fix_wait")
                    done = self.advance(path, 5)
                    self.assertEqual(done["phase"], "pass", done)
                    self.assertFalse(self.checkout(done).exists())
                    call = model.call_args_list[0]
                    self.assertIn("-no-tools", call.args)
                    self.assertIn("read_code=on", call.args)
                    self.assertIn("untrusted", call.args[-1])
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(len(requests), 4)
        self.assertEqual([req[3] for req in requests], [secret] * 4)
        original, fixed = requests[0][2], requests[2][2]
        self.assertEqual(original["description"], "Introduce a concern")
        self.assertEqual(fixed["description"], "Introduce a concern (re-review 2)")
        self.assertEqual(original["revision"], self.orig)
        self.assertEqual(fixed["revision"], done["revision"])
        self.assertRegex(original["key"], r"^[a-f0-9]{64}$")
        self.assertNotEqual(original["key"], fixed["key"])
        self.assertEqual(requests[1][1], "/v1/reviews/" + original["key"])
        self.assertEqual(requests[3][1], "/v1/reviews/" + fixed["key"])
        self.assertIn("-baseline\n+introduced", original["patch"])
        self.assertIn("-baseline\n+fixed", fixed["patch"])
        self.assertEqual(self.git("rev-parse", "HEAD"), self.orig)
        self.assertEqual(self.git("rev-parse", done["branch"] + "^"), self.orig)
        self.assertEqual(self.git("show", done["branch"] + ":code.txt"), "fixed")
        self.assertEqual(self.git("remote"), "")
        self.assertEqual(self.git("status", "--short"), "M code.txt")
        self.assertEqual((self.repo / "code.txt").read_text(), "user uncommitted work\n")

    def test_retry_keeps_key_and_cap_skips_model(self):
        path = self.enqueue(self.orig)
        prepared = self.advance(path)
        self.assertEqual(prepared["base"], self.base)
        prepared["round"] = worker.MAX_ROUNDS
        worker.save(path, prepared)
        with patch.object(worker, "Hub") as hub, patch.object(worker, "shelley") as model:
            call = hub.return_value.call
            call.side_effect = [worker.Retry("offline"), {"status": "fail", "findings": "", "job_id": 1}]
            self.assertEqual(self.advance(path)["phase"], "submit")
            self.assertEqual(self.advance(path)["phase"], "limit")
            self.assertEqual(call.call_args_list[0], call.call_args_list[1])
            model.assert_not_called()
        self.assertEqual(self.git("branch", "--list", "roborev/*"), "")

    def test_original_pass_cleans_checkout_without_touching_refs(self):
        path = self.enqueue(self.orig)
        refs = self.git("show-ref")
        with patch.object(worker, "Hub") as hub, patch.object(worker, "shelley") as model:
            hub.return_value.call.return_value = {"status": "pass", "findings": "", "job_id": 1}
            done = self.advance(path, 3)
            self.assertEqual(done["phase"], "pass")
            self.assertFalse(self.checkout(done).exists())
            self.assertEqual(self.git("show-ref"), refs)
            model.assert_not_called()

    def test_reject_symlink_proposal(self):
        path = self.enqueue(self.orig)
        job = self.advance(path)
        proposal = """```diff
diff --git a/link b/link
new file mode 120000
--- /dev/null
+++ b/link
@@ -0,0 +1 @@
+../outside
\\ No newline at end of file
```"""
        with self.assertRaisesRegex(worker.JobError, "non-regular"):
            worker.model_proposal(self.checkout(job), proposal, self.orig, 1)
        self.assertFalse((self.checkout(job) / "link").is_symlink())

    def test_root_and_interrupted_start(self):
        path = self.enqueue(self.base)
        job = self.advance(path)
        self.assertIn("+baseline", worker.cumulative_patch(self.checkout(job), job["base"], self.base))
        job["phase"] = "starting"
        worker.save(path, job)
        with patch.object(worker, "shelley") as model:
            done = self.advance(path)
            self.assertEqual(done["phase"], "error")
            self.assertIn("duplicate", done["detail"])
            model.assert_not_called()

    def test_private_hooks_path_chain_and_unlink(self):
        self.git("config", "core.hooksPath", ".git/private-hooks")
        directory = self.repo / ".git/private-hooks"
        directory.mkdir()
        hook = directory / "post-commit"
        old = b"#!/bin/sh\nprintf ran > existing-hook.txt\n"
        hook.write_bytes(old)
        hook.chmod(0o750)
        with cwd(self.repo), patch.object(worker.sys, "argv", [worker.__file__]), redirect_stdout(io.StringIO()):
            _, common = worker.repo_details()
            self.assertEqual(worker.hook_path(common), hook)
            worker.manage_hook(hook, "link")
            worker.manage_hook(hook, "link")
            self.git("commit", "--allow-empty", "-qm", "Trigger hook")
            self.assertEqual((self.repo / "existing-hook.txt").read_text(), "ran")
            deadline = time.monotonic() + 3
            while not list((self.state / "jobs").glob("*.json")) and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(list((self.state / "jobs").glob("*.json"))), 1)
            worker.manage_hook(hook, "unlink")
            self.assertEqual(hook.read_bytes(), old)
            self.assertEqual(hook.stat().st_mode & 0o777, 0o750)
            self.assertFalse((directory / worker.BACKUP).exists())
            self.git("config", "core.hooksPath", str(self.root / "shared"))
            with self.assertRaisesRegex(worker.JobError, "unsafe/shared"):
                worker.hook_path(common)

    def test_redirect_blocked_and_nonlocal_does_not_read_token(self):
        hits = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                hits.append(self.path)
                self.send_response(302)
                self.send_header("Location", "/leak")
                self.end_headers()

        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}"
            url_file = self.root / "url"
            token = self.root / "token"
            url_file.write_text(url)
            token.write_text("local-secret")
            try:
                with (patch.object(worker, "LOCAL_URL", url), patch.object(worker, "URL_FILE", url_file),
                      patch.object(worker, "TOKEN_FILE", token)):
                    with self.assertRaisesRegex(worker.JobError, "HTTP 302"):
                        worker.Hub().call("/healthz", health=True)
                    self.assertEqual(hits, ["/healthz"])
                    url_file.write_text("https://example.invalid")
                    token.unlink()
                    self.assertNotIn("X-Roborev-Local-Token", worker.Hub().headers)
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
