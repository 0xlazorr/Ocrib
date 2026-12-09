import os
import secrets
import sqlite3

from broker import hash_password

DB_PATH = os.environ.get("DB_PATH", "platform.db")


def create_test_admin():
    db = sqlite3.connect(DB_PATH)
    cursor = db.cursor()

    password = os.environ.get("TEST_ADMIN_PASSWORD") or secrets.token_urlsafe(12)
    try:
        cursor.execute(
            "INSERT INTO users (username, email, password) VALUES (?, ?, ?)",
            ("testadmin", "test@example.com", hash_password(password)),
        )
        db.commit()
        print("Test admin account created.")
        print("Username: testadmin")
        if not os.environ.get("TEST_ADMIN_PASSWORD"):
            print(f"Generated Password: {password}")
    except sqlite3.IntegrityError:
        print("Error: Account 'testadmin' already exists.")

    db.close()


if __name__ == "__main__":
    create_test_admin()
