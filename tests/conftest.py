"""Shared fixtures. Qt tests run headless: the platform must be chosen before
any QApplication exists, so it is set at import time."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    from tclauncher.ui.theme import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    return app


class _HttpServer:
    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.ignore_range = False
        self.cut_after: dict[str, int | list[int]] = {}
        self.statuses: dict[str, list[int]] = {}
        self.requests: list[tuple[str, dict]] = []
        self.url = ""


@pytest.fixture
def http_server():
    """Local file server with Range support. `files` maps a URL path
    ("/a/b") to bytes; `ignore_range` always answers 200 + full body;
    `cut_after[path]` sends that many bytes then drops the connection (once;
    a list cuts once per element, in order); `statuses[path]` answers the next
    requests with those HTTP statuses and an empty body, one per request."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    state = _HttpServer()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_GET(self):
            from urllib.parse import unquote

            path = unquote(self.path.split("?", 1)[0])
            state.requests.append((path, dict(self.headers)))
            queued = state.statuses.get(path)
            if queued:
                self.send_response(queued.pop(0))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = state.files.get(path)
            if body is None:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            start = 0
            rng = self.headers.get("Range")
            if rng and not state.ignore_range and rng.startswith("bytes="):
                start = int(rng[6:].split("-", 1)[0] or 0)
                if start >= len(body):
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{len(body)}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
            else:
                start = 0
                self.send_response(200)
            chunk = body[start:]
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            cut = state.cut_after.get(path)
            if isinstance(cut, list):
                cut = cut.pop(0) if cut else None
            else:
                state.cut_after.pop(path, None)
            if cut is not None:
                self.wfile.write(chunk[:cut])
                self.wfile.flush()
                self.close_connection = True
                self.connection.close()
                return
            self.wfile.write(chunk)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    state.url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield state
    server.shutdown()
    server.server_close()
