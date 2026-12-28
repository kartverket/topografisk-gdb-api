"""Serve the dev client and forward /api/* to the API, so everything is same-origin:
an unhandled server error (a 500 without CORS headers) still reaches the client.

    python3 server.py              # API at http://localhost:8000, client on :8080
    python3 server.py 8001 8080    # API port, client port
"""

import pathlib
import sys
import urllib.error
import urllib.request
from http.server import HTTPServer, SimpleHTTPRequestHandler

API = f"http://localhost:{sys.argv[1] if len(sys.argv) > 1 else 8000}"
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8080  # noqa: PLR2004 - argv index
# Headers that belong to one connection, or that this server sets itself.
SKIP = {
    "connection",
    "keep-alive",
    "transfer-encoding",
    "content-length",
    "content-encoding",
    "te",
    "trailer",
    "upgrade",
    "host",
    "server",
    "date",
}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(pathlib.Path(__file__).parent), **kwargs)

    def do_GET(self):
        self.forward() if self.path.startswith("/api/") else super().do_GET()

    def forward(self):
        length = int(self.headers.get("content-length") or 0)
        request = urllib.request.Request(  # noqa: S310 - API is a fixed http://localhost URL
            API + self.path.removeprefix("/api"),
            method=self.command,
            data=self.rfile.read(length) if length else None,
        )
        for name, value in self.headers.items():
            if name.lower() not in SKIP:
                request.add_header(name, value)
        try:
            response = urllib.request.urlopen(request)  # noqa: S310 - see above
        except urllib.error.HTTPError as error:
            response = error  # 4xx and 5xx are responses too
        except urllib.error.URLError as error:
            self.send_error(502, f"cannot reach {API}: {error.reason}")
            return
        body = response.read()
        self.send_response(response.status)
        for name, value in response.headers.items():
            if name.lower() not in SKIP:
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = forward  # noqa: N815 - names set by http.server

    def end_headers(self):
        if not self.path.startswith("/api/"):
            self.send_header(
                "Cache-Control", "no-store"
            )  # always the latest client files
        super().end_headers()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print(f"client: http://localhost:{PORT}   /api/ -> {API}")  # noqa: T201 - startup message
    HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
