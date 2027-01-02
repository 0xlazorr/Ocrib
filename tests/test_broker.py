"""Unit and integration tests for Fetch Relay broker (FSM, pairing persistence, security)."""

import io
import json
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout

import broker
import setup_db


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _http_json(url: str, payload: dict | None = None, token: str | None = None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


class TestFetchRelayBroker(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "test_platform.db")
        broker.DB_PATH = self.db_path
        setup_db.DB_PATH = self.db_path
        os.environ["ADMIN_PASSWORD"] = "StrongTestPass123!"
        setup_db.setup()

        with broker.state_lock:
            broker.active_connections.clear()
            broker.pending_pairings.clear()
            broker.sessions.clear()
            broker.reset_tokens.clear()
            broker._rate_limit_buckets.clear()

        self.tcp_port = _free_port()
        self.web_port = _free_port()
        self.tcp_srv = broker.ThreadedTCPServer("127.0.0.1", self.tcp_port)
        self.tcp_thread = threading.Thread(target=self.tcp_srv.start, daemon=True)
        self.tcp_thread.start()

        self.http_srv = broker.ThreadedHTTPServer(("127.0.0.1", self.web_port), broker.WebHandler)
        self.http_thread = threading.Thread(target=self.http_srv.serve_forever, daemon=True)
        self.http_thread.start()

    def tearDown(self):
        self.tcp_srv.stop()
        self.http_srv.shutdown()
        self.http_srv.server_close()
        self.tcp_thread.join(timeout=2.0)
        self.http_thread.join(timeout=2.0)
        self._tmp.cleanup()

    def test_connection_fsm_valid_and_illegal_transitions(self):
        fsm = broker.ConnectionFSM()
        fsm.transition(broker.ConnectionState.PENDING_PAIRING)
        fsm.transition(broker.ConnectionState.AUTHENTICATED)
        fsm.transition(broker.ConnectionState.DISCONNECTED)
        with self.assertRaises(ValueError):
            fsm.transition(broker.ConnectionState.AUTHENTICATED)

    def test_pairing_keeps_agent_socket_alive_and_delivers_download(self):
        base = f"http://127.0.0.1:{self.web_port}"
        st, login_data = _http_json(f"{base}/api/login", {"login_id": "admin", "password": "StrongTestPass123!"})
        self.assertEqual(st, 200)
        session_token = login_data["session_token"]

        # Connect simulated agent with 6-digit PIN
        agent_sock = socket.create_connection(("127.0.0.1", self.tcp_port), timeout=5.0)
        self.addCleanup(agent_sock.close)
        agent_sock.sendall(b"PIN:654321|NAME:TestLinuxBox")
        time.sleep(0.15)

        st, pair_data = _http_json(
            f"{base}/api/pair",
            {"token": "654321", "name": "My Linux Box"},
            token=session_token,
        )
        self.assertEqual(st, 200, pair_data)

        # Agent receives VERIFIED:<token>\n
        verified = agent_sock.recv(1024).decode("utf-8").strip()
        self.assertTrue(verified.startswith("VERIFIED:"))
        device_token = verified.split(":", 1)[1]

        # Wait briefly to verify broker did NOT close the socket after pairing
        time.sleep(0.25)

        # Dispatch download link over the ALREADY paired connection
        st, dl_data = _http_json(
            f"{base}/api/download",
            {"tokens": [device_token], "link": "https://example.org/file.tar.gz"},
            token=session_token,
        )
        self.assertEqual(st, 200)
        self.assertEqual(dl_data["results"][0]["status"], "success")

        received = agent_sock.recv(1024).decode("utf-8")
        self.assertEqual(received, "https://example.org/file.tar.gz\n")

    def test_forgot_password_does_not_leak_reset_token_to_stdout(self):
        base = f"http://127.0.0.1:{self.web_port}"
        buf = io.StringIO()
        with redirect_stdout(buf):
            st, _ = _http_json(f"{base}/api/forgot", {"email": "admin@example.com"})
        self.assertEqual(st, 200)
        output = buf.getvalue()
        with broker.state_lock:
            self.assertEqual(len(broker.reset_tokens), 1)
            secret_tok = next(iter(broker.reset_tokens.keys()))
        self.assertNotIn(secret_tok, output)

    def test_pair_endpoint_enforces_rate_limit(self):
        base = f"http://127.0.0.1:{self.web_port}"
        _, login_data = _http_json(f"{base}/api/login", {"login_id": "admin", "password": "StrongTestPass123!"})
        session_token = login_data["session_token"]

        statuses = []
        for _ in range(broker.PAIR_RATE_LIMIT_MAX + 2):
            st, _ = _http_json(f"{base}/api/pair", {"token": "000000"}, token=session_token)
            statuses.append(st)
        self.assertIn(429, statuses)


if __name__ == "__main__":
    unittest.main()
