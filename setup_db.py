import os
import secrets
import sqlite3

from broker import hash_password

DB_PATH = os.environ.get("DB_PATH", "platform.db")


def setup():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY,
        username TEXT UNIQUE,
        email TEXT UNIQUE,
        password TEXT,
        reset_token TEXT
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS devices (
        hardware_token TEXT PRIMARY KEY,
        user_id INTEGER,
        device_name TEXT,
        status TEXT,
        is_locked INTEGER DEFAULT 0,
        FOREIGN KEY(user_id) REFERENCES users(id)
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS history (
        id INTEGER PRIMARY KEY,
        hardware_token TEXT,
        download_link TEXT,
        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # Only insert admin if users table is empty
    cursor.execute("SELECT COUNT(*) FROM users")
    if cursor.fetchone()[0] == 0:
        admin_password = os.environ.get("ADMIN_PASSWORD")
        generated = False
        if not admin_password:
            admin_password = secrets.token_urlsafe(12)
            generated = True
        cursor.execute(
            "INSERT INTO users (username, email, password) VALUES (?, ?, ?)",
            ("admin", "admin@example.com", hash_password(admin_password)),
        )
        if generated:
            print(f"Default admin account created: admin / {admin_password}")
        else:
            print("Default admin account created using ADMIN_PASSWORD environment variable.")

    conn.commit()
    conn.close()

    try:
        os.chmod(DB_PATH, 0o600)
    except OSError:
        pass

    print(f"Database setup complete at {DB_PATH}")


if __name__ == "__main__":
    setup()
