import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from reviso_cli.client import RevisoClient

DEFAULT = "*"


class _Recorder(BaseHTTPRequestHandler):
    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode() if length else ""
        server = self.server
        server.calls.append({  # type: ignore[attr-defined]
            "method": self.command,
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
            "body": json.loads(raw) if raw else None,
            **({"manifest": self.headers["X-Reviso-Deck-Manifest"]}
               if "X-Reviso-Deck-Manifest" in self.headers else {}),
        })
        route = server.routes.get(  # type: ignore[attr-defined]
            self.path, server.routes[DEFAULT])
        status, payload, location = route(server.calls[-1]) if callable(route) else route
        body = json.dumps(payload).encode()
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = _handle
    do_POST = _handle

    def log_message(self, *args) -> None:  # keep pytest output clean
        pass


def _serve(**routes):
    """Start a fake server. Routes map a path to (status, payload, location)."""
    httpd = HTTPServer(("127.0.0.1", 0), _Recorder)
    httpd.calls = []  # type: ignore[attr-defined]
    httpd.routes = {DEFAULT: (200, {}, "")}  # type: ignore[attr-defined]
    for path, spec in routes.items():
        httpd.routes["/" if path == "root" else path] = spec  # type: ignore[attr-defined]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, thread


def _stop(httpd, thread) -> None:
    httpd.shutdown()
    thread.join(timeout=5)


def _client(httpd) -> RevisoClient:
    host, port = httpd.server_address
    return RevisoClient(f"http://{host}:{port}", "rak_test")
