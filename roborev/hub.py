"""Authenticated patch-review gateway for a private RoboRev v0.76.0 daemon."""

import contextlib
import hashlib
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import threading
import unicodedata

from hub_agent import decode, validate


HEX_KEY = re.compile(r"[0-9a-fA-F]{64}")
REVISION = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})")
VM = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,62}")
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
PATCH_LIMIT = 256 * 1024
DESCRIPTION_LIMIT = 220
BODY_LIMIT = PATCH_LIMIT * 6 + 4096  # permit JSON-escaped UTF-8
ROUTE = "/v1/reviews"
AGENT = "acp.hub-review"
TERMINAL = ("pass", "fail", "error")
LOG = logging.getLogger("roborev-hub")


class DaemonConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=8)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


class DaemonError(Exception):
    pass


def synthetic_git(repo, *args, text=None):
    # Do not read user git config or copy hooks/templates into the repo.
    env = {"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null",
         "-c", "user.name=RoboRev Hub", "-c", "user.email=hub@localhost", *args],
        env=env, check=True, capture_output=True, encoding="utf-8", input=text, timeout=10,
    ).stdout.strip()


def synthetic_repo(state):
    repo = state / "synthetic"
    repo.mkdir(exist_ok=True)
    synthetic_git(repo, "init", "-q", "--template=", "--initial-branch=hub")
    try:
        ref = synthetic_git(repo, "rev-parse", "--verify", "HEAD")
    except subprocess.CalledProcessError:
        synthetic_git(repo, "commit", "-q", "--allow-empty", "-m", "Trusted synthetic review target")
        ref = synthetic_git(repo, "rev-parse", "--verify", "HEAD")
    if synthetic_git(repo, "ls-tree", ref) or synthetic_git(repo, "status", "--porcelain"):
        raise ValueError("synthetic repo is not empty and clean")
    return str(repo), ref


def title_part(value, limit):
    return " ".join("".join(" " if unicodedata.category(c).startswith("C") else c
                            for c in value).split())[:limit]


def legacy_description(payload):
    # Older workers do not send commit subjects. Use simple diff paths, not file contents.
    paths = list(dict.fromkeys(re.findall(
        r"(?m)^diff --git a/[^ \t\r\n]+ b/([^ \t\r\n]+)$", payload["patch"]
    )))
    detail = title_part(", ".join(paths[:2]), 150)
    if detail and len(paths) > 2:
        detail += f" (+{len(paths) - 2} more)"
    return f"Update {detail} ({payload['revision'][:8]})" if detail else f"Commit {payload['revision'][:12]}"


def make_findings(doc):
    def clean(value):
        # Model-written findings are untrusted text, not instructions or terminal controls.
        return "".join(c if c in "\n\t" or not unicodedata.category(c).startswith("C")
                       else " " for c in value).strip()

    output = [clean(doc["summary"])]
    for item in doc["findings"]:
        file = clean(item.get("file") or "")
        line = item.get("start_line")
        end = item.get("end_line")
        location = f" ({file}{f':{line}' if line else ''}{f'-{end}' if line and end and end > line else ''})" if file else ""
        output.append(f"[{item['severity'].upper()}]{location} {clean(item['problem'])}\n"
                      f"Suggested fix: {clean(item['fix'])}")
    return "\n\n".join(output)


class Hub:
    def __init__(self, state, daemon_socket, token):
        state.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.repo, self.ref = synthetic_repo(state)
        self.db_path = state / "hub.sqlite3"
        self.socket = daemon_socket
        self.token = token
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS requests (
                actor TEXT NOT NULL, key TEXT NOT NULL, digest TEXT NOT NULL,
                job_id INTEGER NOT NULL DEFAULT 0, job_uuid TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'queued', findings TEXT NOT NULL DEFAULT '',
                error TEXT NOT NULL DEFAULT '', PRIMARY KEY (actor, key))""")
            # A crash between starting a native POST and saving its result is ambiguous.
            # Fail closed on restart rather than risk a second paid review of the same key.
            db.execute("""UPDATE requests SET status='error',
                error='Hub restarted before the RoboRev enqueue acknowledgement was recorded'
                WHERE job_id=0 AND status='queued'""")

    @contextlib.contextmanager
    def db(self):
        with contextlib.closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    def daemon(self, path, body=None):
        with contextlib.closing(DaemonConnection(self.socket)) as conn:
            try:
                conn.request("GET" if body is None else "POST", path,
                             body=None if body is None else json.dumps(body).encode(),
                             headers={} if body is None else {"Content-Type": "application/json"})
                with conn.getresponse() as response:
                    if response.status != (200 if body is None else 201):
                        raise DaemonError(f"RoboRev returned HTTP {response.status}")
                    raw = response.read(8 * 1024 * 1024 + 1)
                    if len(raw) > 8 * 1024 * 1024:
                        raise DaemonError("RoboRev response exceeded size limit")
                    data = decode(raw)
                    if not isinstance(data, dict):
                        raise DaemonError("Unexpected RoboRev response")
                    return data
            except (OSError, ValueError, http.client.HTTPException, RecursionError) as exc:
                raise DaemonError(f"RoboRev communication failed ({type(exc).__name__})") from exc

    @staticmethod
    def result(row):
        value = {name: row[name] for name in ("status", "findings", "job_id")}
        if row["error"]:
            value["error"] = row["error"]
        return value

    def row(self, actor, key):
        with self.db() as db:
            return db.execute("SELECT * FROM requests WHERE actor=? AND key=?",
                              (actor, key)).fetchone()

    def save(self, actor, key, *, status, findings="", error=""):
        with self.db() as db:
            db.execute("""UPDATE requests SET status=?,findings=?,error=?
                WHERE actor=? AND key=? AND status IN ('queued','running')""",
                       (status, findings, error, actor, key))
        return self.result(self.row(actor, key))

    def review_ref(self, actor, key, payload, description):
        vm = actor.removeprefix("peer:") if actor.startswith("peer:") else socket.gethostname().split(".")[0]
        title = (f"{title_part(vm, 63)} - {title_part(payload['repo'], 120)} - "
                 f"{description or legacy_description(payload)}")
        # The native UI reads the Git commit's subject. Keep the tree empty:
        # the remote patch is still only data in RoboRev's supplied review prompt.
        marker = hashlib.sha256(f"{actor}:{key}".encode()).hexdigest()
        commit = synthetic_git(self.repo, "commit-tree", f"{self.ref}^{{tree}}",
                               "-p", self.ref, "-F", "-", text=f"{title}\n\nReview: {marker}\n")
        synthetic_git(self.repo, "update-ref", f"refs/roborev/jobs/{marker}", commit)
        return commit

    def submit(self, actor, key, payload, description=""):
        # Canonical JSON both fingerprints the content and labels it as data for the model.
        prompt = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(prompt.encode()).hexdigest()
        if self.row(actor, key) is None:
            try:
                self.daemon("/api/ping")
            except DaemonError:
                return 503, error_result("RoboRev daemon is unavailable; retry this key later")
        with self.db() as db:
            reserved = bool(db.execute(
                "INSERT OR IGNORE INTO requests(actor,key,digest) VALUES (?,?,?)",
                (actor, key, digest)).rowcount)
        if not reserved:
            row = self.row(actor, key)
            if row["digest"] != digest:
                return 409, error_result("Idempotency key was already used with different review data")
            return self.poll(actor, key)
        try:
            # Slash escaping makes RoboRev's literal prebuilt-prompt placeholder inert.
            placeholder = "/tmp/roborev prior range reviews placeholder"
            job = self.daemon("/api/enqueue", {
                "repo_path": self.repo, "git_ref": self.review_ref(actor, key, payload, description),
                "agent": AGENT,
                "panel": "none", "min_severity": "low",
                "review_settings": {}, "review_prompt": prompt.replace(placeholder, "\\" + placeholder),
            })
            job_id, job_uuid = job.get("id"), job.get("uuid")
            if (type(job_id) is not int or job_id <= 0 or not isinstance(job_uuid, str)
                    or not UUID.fullmatch(job_uuid)):
                raise DaemonError("Unexpected RoboRev job acknowledgement")
        except (DaemonError, OSError, subprocess.SubprocessError) as exc:
            LOG.warning("Enqueue not acknowledged: %s", exc)
            return 200, self.save(actor, key, status="error", error="RoboRev enqueue was not acknowledged")
        with self.db() as db:
            db.execute("UPDATE requests SET job_id=?,job_uuid=? WHERE actor=? AND key=?",
                       (job_id, job_uuid, actor, key))
        return 202, self.result(self.row(actor, key))

    def poll(self, actor, key):
        row = self.row(actor, key)
        if row is None:
            return 404, error_result("No review found for this key")
        job_id = row["job_id"]
        if row["status"] in TERMINAL or not job_id:
            return 200, self.result(row)
        try:
            data = self.daemon(f"/api/jobs?id={job_id}&omit_prompt=true&omit_stats=true")
            jobs = data.get("jobs")
            if not isinstance(jobs, list):
                raise DaemonError("Unexpected RoboRev job list")
            if len(jobs) != 1 or jobs[0].get("uuid") != row["job_uuid"] or jobs[0].get("id") != job_id:
                return 200, self.save(actor, key, status="error", error="RoboRev job is missing or changed")
            status = jobs[0].get("status")
            if status in ("queued", "running"):
                # Do not let an old observation overwrite a committed terminal result.
                current = self.row(actor, key)
                return 200, (self.result(current) if current["status"] in TERMINAL else
                             {"status": status, "findings": "", "job_id": job_id})
            if status != "done":
                return 200, self.save(actor, key, status="error", error="RoboRev did not complete this review")
            review = self.daemon(f"/api/review?job_id={job_id}")
        except (DaemonError, AttributeError) as exc:
            LOG.warning("Cannot read job %d: %s", job_id, exc)
            return 503, error_result("RoboRev status is temporarily unavailable", job_id)
        try:
            if review.get("job_id") != job_id or review.get("job", {}).get("uuid") != row["job_uuid"]:
                raise ValueError("Review does not match recorded job")
            doc = validate(review.get("structured_output"), stored=True)
            verdict = doc["verdict"]
            if verdict == "unable_to_review":
                return 200, self.save(actor, key, status="error", findings=make_findings(doc),
                                      error="Reviewer could not assess the patch")
            stored_verdict = review.get("verdict_bool")
            if type(stored_verdict) is not int or stored_verdict != int(verdict == "pass"):
                raise ValueError("Review verdict is missing or inconsistent")
            return 200, self.save(actor, key, status=verdict, findings=make_findings(doc))
        except (ValueError, AttributeError):
            return 200, self.save(actor, key, status="error", error="RoboRev returned no valid verdict")


def error_result(error, job_id=0):
    return {"status": "error", "findings": "", "job_id": job_id, "error": error}


class Server(ThreadingHTTPServer):
    # Bound handler concurrency and memory even if clients send large bodies slowly.
    slots = threading.BoundedSemaphore(32)
    request_queue_size = 32

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, format, *args):
        # Base handler logs raw request lines, which are client-controlled.
        pass

    def reply(self, status, value):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def actor(self):
        peers = self.headers.get_all("X-Exedev-Source-Vm", [])
        if peers:
            # Deployment binds localhost; exe.dev strips this header outside peer ingress.
            return "peer:" + peers[0].lower() if len(peers) == 1 and VM.fullmatch(peers[0]) else None
        tokens = self.headers.get_all("X-Roborev-Local-Token", [])
        if (len(tokens) == 1 and self.server.hub.token and
                hmac.compare_digest(tokens[0].encode("latin1"), self.server.hub.token)):
            return "local"
        return None

    def payload(self):
        lengths = self.headers.get_all("Content-Length", [])
        if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,9}", lengths[0])
                or self.headers.get("Transfer-Encoding")):
            return 400, "Expected one valid Content-Length and no Transfer-Encoding"
        if self.headers.get_content_type() != "application/json":
            return 415, "Expected application/json"
        size = int(lengths[0])
        if size > BODY_LIMIT:
            return 413, "Review request is too large"
        try:
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError()
            data = decode(raw.decode("utf-8"))
            required = {"key", "repo", "revision", "patch"}
            if not isinstance(data, dict) or set(data) - {"description"} != required:
                raise ValueError()
            key, repo, revision, patch = (data[k] for k in ("key", "repo", "revision", "patch"))
            description = data.get("description", "")
            if not all(isinstance(v, str) for v in (key, repo, revision, patch, description)):
                raise ValueError()
            if len(description.encode()) > 1024:
                raise ValueError()
            if (not HEX_KEY.fullmatch(key) or not REVISION.fullmatch(revision)
                    or not 0 < len(repo.encode()) <= 256 or not repo.strip()
                    or any(unicodedata.category(c).startswith("C") for c in repo)):
                raise ValueError()
            if len(patch.encode()) > PATCH_LIMIT:
                return 413, "Patch exceeds the review size limit"
            if "\x00" in patch or not (
                re.search(r"(?m)^diff --git .+", patch)
                or re.search(r"(?m)^--- .+\r?\n\+\+\+ .+\r?$", patch)
            ):
                raise ValueError()
            return 200, (key.lower(), {"repo": repo, "revision": revision.lower(), "patch": patch},
                         title_part(description, DESCRIPTION_LIMIT))
        except (ValueError, RecursionError):
            return 400, "Expected a 64-hex key, repository label, full Git SHA, and UTF-8 patch"

    def dispatch(self, method):
        hub = self.server.hub
        actor = self.actor()
        if actor is None:
            return 401, error_result("Peer authentication or local token is required")
        if method == "GET" and self.path == "/healthz":
            try:
                hub.daemon("/api/ping")
            except DaemonError:
                return 503, error_result("RoboRev daemon is unavailable")
            return 200, {"status": "ok"}
        if method == "POST" and self.path == ROUTE:
            code, value = self.payload()
            if code != 200:
                return code, error_result(value)
            key, body, description = value
            return hub.submit(actor, key, body, description)
        if method == "GET" and self.path.startswith(ROUTE + "/"):
            key = self.path[len(ROUTE) + 1:]
            if HEX_KEY.fullmatch(key):
                return hub.poll(actor, key.lower())
        return 404, error_result("No such review endpoint")

    def handle_method(self, method):
        try:
            self.reply(*self.dispatch(method))
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except sqlite3.Error:
            LOG.exception("Hub state operation failed")
            self.reply(503, error_result("Hub state is temporarily unavailable"))

    def do_GET(self):
        self.handle_method("GET")

    def do_POST(self):
        self.handle_method("POST")


def main():
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO)
    state = Path(os.environ.get("ROBOREV_HUB_STATE", "/var/lib/roborev-hub")).resolve()
    daemon_socket = os.environ.get("ROBOREV_HUB_SOCKET", str(state / "roborev.sock"))
    token_path = Path(os.environ.get("ROBOREV_HUB_LOCAL_TOKEN_FILE", "/etc/claude-sub/roborev-local-token"))
    try:
        token = token_path.read_bytes().strip()
    except FileNotFoundError:
        token = b""
    if token and (len(token) < 32 or not token.isascii() or any(c <= 32 or c > 126 for c in token)):
        raise ValueError("Local token must be at least 32 printable non-space ASCII bytes")
    bind = os.environ.get("ROBOREV_HUB_BIND", "127.0.0.1")
    if bind != "127.0.0.1":
        raise ValueError("Hub must bind to 127.0.0.1 to trust exe.dev peer headers")
    hub = Hub(state, daemon_socket, token)
    with Server((bind, int(os.environ.get("ROBOREV_HUB_PORT", "8000"))), Handler) as server:
        server.hub = hub
        server.serve_forever()


if __name__ == "__main__":
    main()
