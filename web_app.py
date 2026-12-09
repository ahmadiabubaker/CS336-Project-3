"""Extra-credit local web frontend for the Project 3 backend."""

from __future__ import annotations

import argparse
import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from database_llm import add_connection_arguments, create_engine, credentials


ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"


def make_handler(engine):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, data: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            routes = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css"}
            name = routes.get(self.path)
            if name is None:
                self._send(404, b"Not found", "text/plain; charset=utf-8")
                return
            path = STATIC / name
            content_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
            self._send(200, path.read_bytes(), content_type + "; charset=utf-8")

        def do_POST(self) -> None:
            if self.path != "/api/query":
                self._send(404, b"Not found", "text/plain; charset=utf-8")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > 16_384:
                    raise ValueError("Request is empty or too large")
                payload = json.loads(self.rfile.read(length))
                question = payload.get("question", "")
                if not isinstance(question, str):
                    raise ValueError("Question must be text")
                if question == "exit":
                    response = {"exit": True}
                else:
                    response = engine.ask(question)
                status = 200
            except (ValueError, RuntimeError) as exc:
                response = {"error": str(exc)}
                status = 400
            except Exception as exc:
                response = {"error": f"Unexpected server error: {exc}"}
                status = 500
            self._send(status, json.dumps(response, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def log_message(self, format: str, *args) -> None:
            print("Web:", format % args)

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_connection_arguments(parser)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    username, password = credentials(args)
    engine = create_engine(args.ssh_host, username, password, args.model,
                           args.remote_script, args.database, args.db_host)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(engine))
    except OSError as exc:
        engine.close()
        print(f"Port {args.port} is unavailable: {exc}. Try --port 8766.")
        return 1
    print(f"Open http://127.0.0.1:{args.port} in your browser")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
