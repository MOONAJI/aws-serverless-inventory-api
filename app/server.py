"""HTTP server that runs the inventory API as a container (ECS Fargate).

Each HTTP request is turned into the same event shape that API Gateway and
Lambda Function URLs send (payload format 2.0) and passed to lambda_handler,
so routing, validation, and storage code are shared by every deployment.

Run locally:  PORT=8080 BUCKET_NAME=<bucket> python3 -m app.server
"""
import json
import logging
import os
import signal
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from app.handler import lambda_handler

MAX_BODY_BYTES = 64 * 1024
_JSON = {"Content-Type": "application/json"}


class InventoryRequestHandler(BaseHTTPRequestHandler):
    server_version = "inventory-api"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def _send(self, status, body, headers=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, status, payload):
        self._send(status, json.dumps(payload), _JSON)

    def _read_body(self):
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            return None
        try:
            length = int(raw_length)
        except ValueError:
            raise ValueError("invalid Content-Length")
        if length < 0:
            raise ValueError("invalid Content-Length")
        if length > MAX_BODY_BYTES:
            raise OverflowError
        if length == 0:
            return None
        return self.rfile.read(length).decode("utf-8", errors="replace")

    def _dispatch(self):
        parts = urlsplit(self.path)

        # Health check for the load balancer target group.
        if parts.path == "/health":
            if self.command == "GET":
                return self._send_json(200, {"status": "ok"})
            self.close_connection = True  # the body was not read; do not reuse the connection
            return self._send_json(405, {"error": "method not allowed"})

        try:
            body = self._read_body()
        except OverflowError:
            self.close_connection = True
            return self._send_json(413, {"error": "request body too large"})
        except ValueError as exc:
            self.close_connection = True
            return self._send_json(400, {"error": str(exc)})

        event = {
            "version": "2.0",
            "rawPath": parts.path,
            "rawQueryString": parts.query,
            "headers": {name.lower(): value for name, value in self.headers.items()},
            "requestContext": {
                "http": {
                    "method": self.command,
                    "path": parts.path,
                    "sourceIp": self.client_address[0],
                }
            },
            "isBase64Encoded": False,
        }
        if body is not None:
            event["body"] = body

        result = lambda_handler(event, None)
        self._send(result["statusCode"], result.get("body", ""), result.get("headers"))

    do_GET = _dispatch
    do_POST = _dispatch
    do_PUT = _dispatch
    do_DELETE = _dispatch
    do_PATCH = _dispatch

    def log_message(self, fmt, *args):
        logging.info("%s - %s", self.client_address[0], fmt % args)


def make_server(port, host="0.0.0.0"):
    return ThreadingHTTPServer((host, port), InventoryRequestHandler)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    port = int(os.environ.get("PORT", "8080"))
    server = make_server(port)
    # ECS stops a task with SIGTERM; exit cleanly so in-flight work is not cut mid-write.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    logging.info("inventory-api listening on port %d", port)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        logging.info("inventory-api stopped")


if __name__ == "__main__":
    main()
