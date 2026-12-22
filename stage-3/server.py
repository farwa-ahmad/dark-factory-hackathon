"""Exposure HTTP adapter. One lock orders all fleet observations and commits."""
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import socket
import threading
from urllib.parse import parse_qsl, unquote, urlsplit

from journal import Journal
from validation import Error, decode, encode, require, validate


DASHBOARD = Path(__file__).with_name("dashboard.html").read_bytes()

ROUTES = [
    ("GET", r"/deployments/([^/]+)", "deployment", ("ops", "team")),
    ("GET", r"/advisories/([^/]+)", "advisory", ("ops",)),
    ("GET", r"/exposures", "exposures", ("ops", "team")),
    ("GET", r"/summary", "summary", ("ops",)),
    ("POST", r"/tokens", "tokens", ("ops",)),
    ("POST", r"/releases", "releases", ("feed",)),
    ("POST", r"/yanks", "yanks", ("feed",)),
    ("POST", r"/freezes", "freezes", ("ops", "team")),
    ("POST", r"/advisories", "advisories", ("feed",)),
    ("POST", r"/advisories/([^/]+)/exploited", "exploited", ("feed",)),
    ("POST", r"/deployments/([^/]+)/scans", "scans", ("scanner",)),
    ("POST", r"/deployments/([^/]+)/changes", "changes", ("ops",)),
    ("POST", r"/plans", "plans", ("ops",)),
]


def route(method, path, caller):
    for verb, expression, action, roles in ROUTES:
        match = re.fullmatch(expression, path) if verb == method else None
        if match:
            if caller.partition("/")[0] not in roles:
                raise Error(403, "forbidden")
            return action, match.group(1) if match.groups() else None
    raise Error(404, "not_found")


def fingerprint(raw):
    try:
        body = decode(raw)
        return body, sha256(b"json:" + encode(body)).hexdigest()
    except (Error, RecursionError):
        return None, sha256(b"raw:" + raw).hexdigest()


class Service:
    def __init__(self, filename):
        self.journal = Journal(filename)
        self.lock = threading.Lock()

    def request(self, method, url, auth="", key="", raw=b""):
        with self.lock:
            try:
                return self.dispatch(method, url, auth, key, raw)
            except Error as exc:
                status, body = exc.response()
                return status, encode(body)

    def dispatch(self, method, url, auth, key, raw):
        parts = urlsplit(url)
        path = unquote(parts.path)
        if method == "GET" and path == "/dashboard":
            return 200, DASHBOARD
        if method == "GET" and path == "/health":
            return 200, b'{"ready":true}'
        if method == "POST" and path == "/_test/reset":
            config = decode(raw)
            require(isinstance(config, dict))
            self.journal.reset(config)
            return 204, b""
        if method == "GET" and path == "/_test/export":
            return 200, encode(self.journal.history.export())
        if method == "POST" and path == "/_test/import":
            self.journal.restore(decode(raw))
            return 204, b""

        fleet = self.journal.history.fleet
        scheme, _, token = auth.partition(" ")
        caller = fleet.callers.get(token) if scheme.lower() == "bearer" else None
        if caller is None:
            raise Error(401, "unauthenticated")
        action, target = route(method, path, caller)
        if method == "POST":
            return self.post(fleet, caller, path, action, target, key, raw)
        fleet.check_path(caller, action, target)
        query = parse_qsl(parts.query, keep_blank_values=True)
        params = dict(query)
        require(len(params) == len(query))
        if action == "deployment":
            reply = fleet.deployment(target, snapshot=fleet.as_of(params))
        elif action == "advisory":
            reply = {"advisory": fleet.advisories[target]}
        elif action == "exposures":
            reply = fleet.page(caller, params)
        else:
            reply = fleet.summary(fleet.as_of(params))
        return 200, encode(reply)

    def post(self, fleet, caller, path, action, target, key, raw):
        valid_key = 1 <= len(key) <= 200
        previous = fleet.completed.get((caller, key))
        body, digest = fingerprint(raw)
        day = token = None
        try:
            fleet.check_path(caller, action, target)
            validate(action, body)
            require(valid_key)
            if previous:
                old_path, old_digest, response = previous
                if (old_path, old_digest) != (path, digest):
                    raise Error(409, "idempotency_key_reuse")
                return response
            status, reply = fleet.decide(caller, action, target, body)
            day = body["day"]
            token = body.get("token")
        except Error as exc:
            if previous and previous[:2] == (path, digest):
                # A formerly missing path may now resolve. Preserve the original
                # refusal even if the request would now fail body validation.
                return previous[2]
            if not valid_key or previous:
                raise
            status, reply = exc.response()
        return self.journal.append([caller, key, path, digest, status, reply, day, token])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 15
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def read_body(self):
        limit = 256 * 1024 * 1024 if self.path.startswith("/_test/import") else 4 * 1024 * 1024
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            buf = bytearray()
            while True:
                size = int(self.rfile.readline(1024).split(b";", 1)[0], 16)
                require(0 <= size <= limit - len(buf))
                buf.extend(self.rfile.read(size))
                require(self.rfile.read(2) == b"\r\n")
                if size == 0:
                    return bytes(buf)
        size = int(self.headers.get("Content-Length", 0))
        require(0 <= size <= limit)
        data = self.rfile.read(size)
        require(len(data) == size)
        return data

    def handle_call(self):
        try:
            try:
                raw = self.read_body()
            except (Error, ValueError):
                self.close_connection = True
                raw = b""
            keys = self.headers.get_all("Idempotency-Key", [])
            auth = self.headers.get_all("Authorization", [])
            status, data = self.server.service.request(
                self.command, self.path, auth[0] if len(auth) == 1 else "",
                keys[0] if len(keys) == 1 else "", raw)
            self.send_response(status)
            if status != 204:
                self.send_header("Content-Type", "text/html; charset=utf-8" if data is DASHBOARD else "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                if data is DASHBOARD:
                    self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
                self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if data:
                self.wfile.write(data)
        except (ConnectionError, socket.timeout):
            self.close_connection = True

    do_GET = do_POST = handle_call


class Server(ThreadingHTTPServer):
    request_queue_size = 128


if __name__ == "__main__":
    service = Service(os.environ.get("EXPOSURE_DB", "fleet.db"))
    with Server((os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8080"))), Handler) as server:
        server.service = service
        server.serve_forever()
