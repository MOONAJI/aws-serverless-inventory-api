"""Runs the HTTP server on a free local port against an in-memory repository."""
import http.client
import json
import threading
import unittest

from app import handler
from app.server import MAX_BODY_BYTES, make_server
from tests.test_handler import InMemoryRepository


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = make_server(0, host="127.0.0.1")
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        handler._repository = None

    def setUp(self):
        handler._repository = InMemoryRepository()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        payload = json.dumps(body) if isinstance(body, (dict, list)) else body
        conn.request(method, path, body=payload, headers=headers or {"Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read().decode()
        conn.close()
        return response.status, (json.loads(raw) if raw else None)

    def test_health(self):
        self.assertEqual(self.request("GET", "/health"), (200, {"status": "ok"}))
        self.assertEqual(self.request("POST", "/health", {})[0], 405)

    def test_full_crud_over_http(self):
        status, item = self.request("POST", "/items", {"name": "Multimeter", "quantity": 4})
        self.assertEqual(status, 201)
        path = "/items/" + item["item_id"]
        self.assertEqual(self.request("GET", path)[1]["quantity"], 4)
        self.assertEqual(self.request("PUT", path, {"quantity": 1})[1]["quantity"], 1)
        self.assertEqual(self.request("GET", "/items")[1]["count"], 1)
        self.assertEqual(self.request("DELETE", path)[0], 200)
        self.assertEqual(self.request("GET", path)[0], 404)

    def test_query_string_is_ignored_by_routing(self):
        self.assertEqual(self.request("GET", "/items?limit=5")[0], 200)

    def test_validation_and_unknown_route(self):
        self.assertEqual(self.request("POST", "/items", {"quantity": 1})[0], 400)
        self.assertEqual(self.request("GET", "/nope")[0], 404)
        self.assertEqual(self.request("PATCH", "/items", {})[0], 405)

    def test_body_too_large_is_rejected(self):
        status, body = self.request("POST", "/items", "x" * (MAX_BODY_BYTES + 1))
        self.assertEqual(status, 413)
        self.assertEqual(body["error"], "request body too large")

    def test_post_without_body_returns_400(self):
        self.assertEqual(self.request("POST", "/items", headers={"Content-Length": "0"})[0], 400)


if __name__ == "__main__":
    unittest.main()
