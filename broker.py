from __future__ import annotations

import hashlib
import hmac
import http.server
import json
import os
import secrets
import signal
import socket
import socketserver
import sqlite3
import threading
import time
import urllib.parse
from contextlib import closing
from enum import Enum

PBKDF2_ITERATIONS = 200_000
MAX_BODY_BYTES = 65_536
MAX_URL_LENGTH = 2048
MAX_ACTIVE_CONNECTIONS = 1024
MAX_PENDING_PAIRINGS = 256
MAX_SESSIONS = 1000
SESSION_TTL_SECONDS = 86_400
RESET_TOKEN_TTL_SECONDS = 900
STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/index.css": "index.css",
    "/index.js": "index.js",
}


class DeviceStatus(str, Enum):
    """Explicit lifecycle state machine for remote agent device connectivity."""
    ONLINE = "online"
    OFFLINE = "offline"


class ConnectionState(str, Enum):
    """Explicit FSM states for a TCP agent connection."""
    AWAITING_HANDSHAKE = "awaiting_handshake"
    PENDING_PAIRING = "pending_pairing"
    AUTHENTICATED = "authenticated"
    DISCONNECTED = "disconnected"


class ConnectionFSM:
    """Validated finite state machine for TCP agent connections."""

    ALLOWED_TRANSITIONS = {
        ConnectionState.AWAITING_HANDSHAKE: {
            ConnectionState.PENDING_PAIRING,
            ConnectionState.AUTHENTICATED,
            ConnectionState.DISCONNECTED,
        },
        ConnectionState.PENDING_PAIRING: {
            ConnectionState.AUTHENTICATED,
            ConnectionState.DISCONNECTED,
        },
        ConnectionState.AUTHENTICATED: {
            ConnectionState.DISCONNECTED,
        },
        ConnectionState.DISCONNECTED: set(),
    }

    def __init__(self):
        self._state = ConnectionState.AWAITING_HANDSHAKE

    @property
    def state(self) -> ConnectionState:
        return self._state

    def transition(self, new_state: ConnectionState) -> None:
        if new_state not in self.ALLOWED_TRANSITIONS[self._state]:
            raise ValueError(
                f"Invalid connection transition: {self._state.value} -> {new_state.value}"
            )
        self._state = new_state


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("ascii"), PBKDF2_ITERATIONS
    ).hex()
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${digest}"


def verify_password(password: str, stored: str) -> tuple[bool, bool]:
    """Verify password against stored hash. Returns (is_valid, needs_rehash)."""
    if not isinstance(password, str) or not isinstance(stored, str):
        return False, False
    if stored.startswith("pbkdf2_sha256$"):
        parts = stored.split("$")
        if len(parts) != 4:
            return False, False
        try:
            iterations = int(parts[1])
        except ValueError:
            return False, False
        salt, expected_hex = parts[2], parts[3]
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("ascii"), iterations
        ).hex()
        return hmac.compare_digest(digest, expected_hex), iterations < PBKDF2_ITERATIONS
    # Legacy plaintext fallback with constant-time comparison; caller should upgrade hash
    return hmac.compare_digest(password, stored), True


def validate_download_url(url: str) -> bool:
    if not isinstance(url, str):
        return False
    url = url.strip()
    if not url or len(url) > MAX_URL_LENGTH:
        return False
    if any(ch in url for ch in ("\r", "\n", "\x00")):
        return False
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


# Configuration from environment variables
WEB_PORT = int(os.environ.get("WEB_PORT", 5000))
TCP_PORT = int(os.environ.get("TCP_PORT", 8080))
DB_PATH = os.environ.get("DB_PATH", "platform.db")
BIND_ADDR = os.environ.get("BIND_ADDR", "0.0.0.0")
ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "")

state_lock = threading.Lock()
active_connections: dict[str, socket.socket] = {}
pending_pairings: dict[str, dict] = {}
sessions: dict[str, dict] = {}
reset_tokens: dict[str, dict] = {}


def create_session(user_id: int, username: str) -> str:
    now = time.time()
    token = secrets.token_urlsafe(32)
    with state_lock:
        expired = [k for k, v in sessions.items() if v["expires_at"] <= now]
        for k in expired:
            del sessions[k]
        if len(sessions) >= MAX_SESSIONS:
            oldest_key = min(sessions, key=lambda k: sessions[k]["expires_at"])
            del sessions[oldest_key]
        sessions[token] = {
            "user_id": user_id,
            "username": username,
            "expires_at": now + SESSION_TTL_SECONDS,
        }
    return token


def get_session(token: str) -> dict | None:
    if not token:
        return None
    now = time.time()
    with state_lock:
        session = sessions.get(token)
        if not session:
            return None
        if session["expires_at"] <= now:
            del sessions[token]
            return None
        return dict(session)


def revoke_session(token: str) -> None:
    if not token:
        return
    with state_lock:
        sessions.pop(token, None)


def revoke_user_sessions(user_id: int) -> None:
    """Revokes all active sessions belonging to a user (e.g. after password reset)."""
    with state_lock:
        to_remove = [k for k, v in sessions.items() if v.get("user_id") == user_id]
        for k in to_remove:
            del sessions[k]


class ThreadedTCPServer:
    def __init__(self, host, port):
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind((host, port))
        self.server.listen(16)
        self._stop_event = threading.Event()

    def stop(self):
        self._stop_event.set()
        try:
            self.server.close()
        except OSError:
            pass

    def start(self):
        print(f"Device TCP Server active on {BIND_ADDR}:{TCP_PORT}")
        self.server.settimeout(1.0)
        while not self._stop_event.is_set():
            try:
                conn, _addr = self.server.accept()
                threading.Thread(
                    target=self.handle_client, args=(conn,), daemon=True
                ).start()
            except socket.timeout:
                continue
            except OSError:
                if self._stop_event.is_set():
                    break
            except Exception as e:
                print(f"TCP Accept error: {e}")

    def handle_client(self, conn):
        fsm = ConnectionFSM()
        token = ""
        pin = ""
        try:
            conn.settimeout(60)  # 1 minute timeout for initial handshake
            raw = conn.recv(1024)
            if not raw:
                return
            data = raw.decode("utf-8", errors="replace").strip()

            if data.startswith("PIN:"):
                # Format: PIN:123456|NAME:hostname
                parts = data.split("|")
                pin = parts[0].split(":", 1)[1].strip()
                hostname = (
                    parts[1].split(":", 1)[1].strip()[:128]
                    if len(parts) > 1 and ":" in parts[1]
                    else "Unknown Device"
                )
                if not pin or len(pin) != 6 or not pin.isdigit():
                    conn.sendall(b"ERROR:INVALID_PIN")
                    return

                paired_event = threading.Event()
                pairing_entry = {
                    "socket": conn,
                    "hostname": hostname,
                    "created_at": time.time(),
                    "event": paired_event,
                    "promoted_token": None,
                }
                with state_lock:
                    if len(pending_pairings) >= MAX_PENDING_PAIRINGS:
                        conn.sendall(b"ERROR:SERVER_BUSY")
                        return
                    pending_pairings[pin] = pairing_entry

                fsm.transition(ConnectionState.PENDING_PAIRING)
                print(f"Device waiting for PIN verification ({hostname})")

                # Wait up to 5 minutes for pairing; if promoted, keep socket open in AUTHENTICATED state!
                deadline = time.time() + 300
                while not self._stop_event.is_set() and time.time() < deadline:
                    if paired_event.wait(timeout=1.0):
                        break
                    with state_lock:
                        still_pending = (
                            pin in pending_pairings
                            and pending_pairings[pin]["socket"] is conn
                        )
                    if not still_pending:
                        break

                promoted = pairing_entry.get("promoted_token")
                if not promoted:
                    return

                token = promoted
                fsm.transition(ConnectionState.AUTHENTICATED)
                print(f"Device paired and active: {hostname}")

                conn.settimeout(60)
                while not self._stop_event.is_set():
                    try:
                        chunk = conn.recv(1024)
                        if not chunk:
                            break
                    except socket.timeout:
                        continue
                return

            elif data.startswith("TOKEN:"):
                token = data.split(":", 1)[1].strip()
                if not token:
                    conn.sendall(b"ERROR:INVALID_TOKEN")
                    return

                with closing(sqlite3.connect(DB_PATH)) as db:
                    cursor = db.cursor()
                    cursor.execute(
                        "SELECT device_name FROM devices WHERE hardware_token=?",
                        (token,),
                    )
                    row = cursor.fetchone()
                    if not row:
                        conn.sendall(b"ERROR:INVALID_TOKEN")
                        return

                    device_name = row[0]
                    with state_lock:
                        if (
                            token not in active_connections
                            and len(active_connections) >= MAX_ACTIVE_CONNECTIONS
                        ):
                            conn.sendall(b"ERROR:SERVER_BUSY")
                            return
                        active_connections[token] = conn

                    cursor.execute(
                        "UPDATE devices SET status=? WHERE hardware_token=?",
                        (DeviceStatus.ONLINE.value, token),
                    )
                    db.commit()

                fsm.transition(ConnectionState.AUTHENTICATED)
                print(f"Device reconnected: {device_name}")

                conn.settimeout(60)
                while not self._stop_event.is_set():
                    try:
                        chunk = conn.recv(1024)
                        if not chunk:
                            break
                    except socket.timeout:
                        continue
            else:
                conn.sendall(b"ERROR:INVALID_HANDSHAKE")

        except Exception:
            pass
        finally:
            if fsm.state != ConnectionState.DISCONNECTED:
                fsm.transition(ConnectionState.DISCONNECTED)
            with state_lock:
                if token and active_connections.get(token) is conn:
                    del active_connections[token]
                if pin and pending_pairings.get(pin, {}).get("socket") is conn:
                    del pending_pairings[pin]

            if token:
                try:
                    with closing(sqlite3.connect(DB_PATH)) as db:
                        db.execute(
                            "UPDATE devices SET status=? WHERE hardware_token=?",
                            (DeviceStatus.OFFLINE.value, token),
                        )
                        db.commit()
                except Exception:
                    pass
            try:
                conn.close()
            except OSError:
                pass


class WebHandler(http.server.SimpleHTTPRequestHandler):
    def _send_cors_headers(self):
        if ALLOWED_ORIGIN:
            self.send_header("Access-Control-Allow-Origin", ALLOWED_ORIGIN)
            self.send_header("Vary", "Origin")

    def send_json(self, status, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _get_authenticated_session(self) -> dict | None:
        auth_header = self.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            return get_session(auth_header[7:].strip())
        return None

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()

    def do_GET(self):
        parsed_path = urllib.parse.urlparse(self.path)

        if parsed_path.path in STATIC_FILES:
            self.path = "/" + STATIC_FILES[parsed_path.path]
            return http.server.SimpleHTTPRequestHandler.do_GET(self)

        if parsed_path.path == "/api/dashboard":
            session = self._get_authenticated_session()
            if not session:
                return self.send_json(401, {"error": "Authentication required"})

            user_id = session["user_id"]
            try:
                with closing(sqlite3.connect(DB_PATH)) as db:
                    cursor = db.cursor()
                    cursor.execute(
                        "SELECT hardware_token, device_name, status, is_locked FROM devices WHERE user_id=?",
                        (user_id,),
                    )
                    devices = [
                        {
                            "token": r[0],
                            "name": r[1],
                            "status": r[2],
                            "is_locked": bool(r[3]),
                        }
                        for r in cursor.fetchall()
                    ]

                    cursor.execute(
                        """
                        SELECT d.device_name, h.download_link, h.timestamp
                        FROM history h
                        JOIN devices d ON h.hardware_token = d.hardware_token
                        WHERE d.user_id=? ORDER BY h.id DESC LIMIT 10
                        """,
                        (user_id,),
                    )
                    history = [
                        {"name": r[0], "link": r[1], "time": r[2]}
                        for r in cursor.fetchall()
                    ]
                return self.send_json(200, {"devices": devices, "history": history})
            except Exception:
                return self.send_json(500, {"error": "Internal server error"})

        return self.send_json(404, {"error": "Not found"})

    def do_POST(self):
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.send_json(400, {"error": "Invalid Content-Length"})

        if content_length <= 0:
            return self.send_json(400, {"error": "Empty payload"})
        if content_length > MAX_BODY_BYTES:
            return self.send_json(413, {"error": "Payload too large"})

        post_data = self.rfile.read(content_length).decode("utf-8", errors="replace")
        try:
            data = json.loads(post_data)
        except json.JSONDecodeError:
            return self.send_json(400, {"error": "Invalid JSON"})

        if not isinstance(data, dict):
            return self.send_json(400, {"error": "Invalid JSON object"})

        with closing(sqlite3.connect(DB_PATH)) as db:
            cursor = db.cursor()

            if self.path == "/api/login":
                login_id = str(data.get("login_id") or "").strip()
                password = str(data.get("password") or "")
                if not login_id or not password:
                    return self.send_json(400, {"error": "Missing credentials"})

                cursor.execute(
                    "SELECT id, username, password FROM users WHERE username=? OR email=?",
                    (login_id, login_id),
                )
                user = cursor.fetchone()
                if user:
                    valid, needs_rehash = verify_password(password, user[2])
                    if valid:
                        if needs_rehash:
                            cursor.execute(
                                "UPDATE users SET password=? WHERE id=?",
                                (hash_password(password), user[0]),
                            )
                            db.commit()
                        session_token = create_session(user[0], user[1])
                        return self.send_json(
                            200,
                            {
                                "id": user[0],
                                "username": user[1],
                                "session_token": session_token,
                            },
                        )
                return self.send_json(401, {"error": "Invalid credentials"})

            elif self.path == "/api/logout":
                auth_header = self.headers.get("Authorization", "")
                if auth_header.startswith("Bearer "):
                    revoke_session(auth_header[7:].strip())
                return self.send_json(200, {"message": "Logged out"})

            elif self.path == "/api/register":
                username = str(data.get("username") or "").strip()
                email = str(data.get("email") or "").strip()
                password = str(data.get("password") or "")
                if not username or not email or len(password) < 6:
                    return self.send_json(
                        400,
                        {"error": "Username, email, and password (min 6 chars) are required"},
                    )
                try:
                    cursor.execute(
                        "INSERT INTO users (username, email, password) VALUES (?, ?, ?)",
                        (username, email, hash_password(password)),
                    )
                    db.commit()
                    return self.send_json(200, {"message": "Account created"})
                except sqlite3.IntegrityError:
                    return self.send_json(
                        400, {"error": "Username or Email already exists"}
                    )

            elif self.path == "/api/forgot":
                email = str(data.get("email") or "").strip()
                if email:
                    cursor.execute("SELECT id FROM users WHERE email=?", (email,))
                    row = cursor.fetchone()
                    if row:
                        reset_token = secrets.token_urlsafe(16)
                        now = time.time()
                        with state_lock:
                            expired = [
                                k for k, v in reset_tokens.items() if v["expires_at"] <= now
                            ]
                            for k in expired:
                                del reset_tokens[k]
                            if len(reset_tokens) < MAX_SESSIONS:
                                reset_tokens[reset_token] = {
                                    "user_id": row[0],
                                    "expires_at": now + RESET_TOKEN_TTL_SECONDS,
                                }
                        print(f"[SECURITY] Password reset token generated for user_id={row[0]}: {reset_token}")
                return self.send_json(
                    200, {"message": "If the email exists, a token was generated."}
                )

            elif self.path == "/api/reset":
                token = str(data.get("token") or "").strip()
                new_password = str(data.get("password") or "")
                if not token or len(new_password) < 6:
                    return self.send_json(
                        400, {"error": "Valid token and password (min 6 chars) are required"}
                    )
                now = time.time()
                user_id = None
                with state_lock:
                    entry = reset_tokens.get(token)
                    if entry and entry["expires_at"] > now:
                        user_id = entry["user_id"]
                        del reset_tokens[token]
                if user_id is not None:
                    cursor.execute(
                        "UPDATE users SET password=?, reset_token=NULL WHERE id=?",
                        (hash_password(new_password), user_id),
                    )
                    db.commit()
                    revoke_user_sessions(user_id)
                    return self.send_json(200, {"message": "Password updated successfully"})
                return self.send_json(400, {"error": "Invalid or expired token"})

            elif self.path == "/api/pair":
                session = self._get_authenticated_session()
                if not session:
                    return self.send_json(401, {"error": "Authentication required"})

                submitted_pin = str(data.get("token") or "").strip()
                with state_lock:
                    device_info = pending_pairings.pop(submitted_pin, None)

                if not device_info:
                    return self.send_json(
                        400, {"error": "Invalid PIN or device not waiting."}
                    )

                new_token = secrets.token_hex(32)
                final_name = str(data.get("name") or "").strip()[:128]
                if not final_name:
                    final_name = device_info["hostname"]

                try:
                    cursor.execute(
                        "INSERT INTO devices (hardware_token, user_id, device_name, status) VALUES (?, ?, ?, ?)",
                        (
                            new_token,
                            session["user_id"],
                            final_name,
                            DeviceStatus.ONLINE.value,
                        ),
                    )
                    db.commit()
                    device_socket = device_info["socket"]
                    with state_lock:
                        active_connections[new_token] = device_socket
                    device_socket.sendall(f"VERIFIED:{new_token}".encode("utf-8"))
                    device_info["promoted_token"] = new_token
                    if "event" in device_info:
                        device_info["event"].set()
                    return self.send_json(200, {"message": "Device successfully linked."})
                except Exception:
                    return self.send_json(500, {"error": "Failed to link device"})

            elif self.path == "/api/toggle_lock":
                session = self._get_authenticated_session()
                if not session:
                    return self.send_json(401, {"error": "Authentication required"})

                token = str(data.get("token") or "").strip()
                try:
                    cursor.execute(
                        "UPDATE devices SET is_locked = NOT is_locked WHERE hardware_token=? AND user_id=?",
                        (token, session["user_id"]),
                    )
                    db.commit()
                    if cursor.rowcount == 0:
                        return self.send_json(404, {"error": "Device not found"})
                    return self.send_json(200, {"message": "Lock status updated"})
                except Exception:
                    return self.send_json(500, {"error": "Internal server error"})

            elif self.path == "/api/download":
                session = self._get_authenticated_session()
                if not session:
                    return self.send_json(401, {"error": "Authentication required"})

                tokens = data.get("tokens", [])
                if not isinstance(tokens, list):
                    return self.send_json(400, {"error": "Invalid tokens list"})
                if not tokens and data.get("token"):
                    tokens = [data.get("token")]

                link = str(data.get("link") or "").strip()
                if not validate_download_url(link):
                    return self.send_json(
                        400, {"error": "Invalid download URL (must be http:// or https://)"}
                    )

                results = []
                for token in tokens[:64]:
                    token = str(token or "").strip()
                    cursor.execute(
                        "SELECT is_locked, device_name FROM devices WHERE hardware_token=? AND user_id=?",
                        (token, session["user_id"]),
                    )
                    row = cursor.fetchone()
                    if not row:
                        results.append(
                            {"token": token, "status": "error", "message": "Device not found"}
                        )
                        continue

                    if row[0]:
                        results.append(
                            {
                                "token": token,
                                "name": row[1],
                                "status": "locked",
                                "message": "Device is LOCKED",
                            }
                        )
                        continue

                    with state_lock:
                        conn = active_connections.get(token)

                    if conn is not None:
                        try:
                            conn.sendall(link.encode("utf-8"))
                            cursor.execute(
                                "INSERT INTO history (hardware_token, download_link) VALUES (?, ?)",
                                (token, link),
                            )
                            db.commit()
                            results.append(
                                {"token": token, "name": row[1], "status": "success"}
                            )
                        except OSError:
                            results.append(
                                {
                                    "token": token,
                                    "name": row[1],
                                    "status": "error",
                                    "message": "Socket error",
                                }
                            )
                    else:
                        results.append(
                            {"token": token, "name": row[1], "status": DeviceStatus.OFFLINE.value}
                        )

                return self.send_json(200, {"results": results})

            return self.send_json(404, {"error": "Not found"})


class ThreadedHTTPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def run_web_server(tcp_server=None):
    print(f"Web API active on {BIND_ADDR}:{WEB_PORT}")
    server = ThreadedHTTPServer((BIND_ADDR, WEB_PORT), WebHandler)

    def _shutdown_handler(_signum, _frame):
        if tcp_server is not None:
            tcp_server.stop()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _shutdown_handler)
    signal.signal(signal.SIGTERM, _shutdown_handler)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    if not os.path.exists(DB_PATH):
        print("Database not found. Please run setup_db.py first.")

    tcp_server = ThreadedTCPServer(BIND_ADDR, TCP_PORT)
    threading.Thread(target=tcp_server.start, daemon=True).start()
    run_web_server(tcp_server)
