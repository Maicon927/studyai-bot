import sqlite3
from pathlib import Path
from cryptography.fernet import Fernet
import os
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
key = os.getenv("ENCRYPTION_KEY")
if not key:
    key = Fernet.generate_key()
cipher = Fernet(key)

def encrypt(text: str) -> str:
    return cipher.encrypt(text.encode()).decode()

def decrypt(token: str) -> str:
    return cipher.decrypt(token.encode()).decode()

BASE_DIR = Path(__file__).resolve().parent.parent
if os.path.exists("E:/Main"):
    DB_DIR = Path("E:/Main")
else:
    DB_DIR = BASE_DIR

DB_PATH = str(DB_DIR / "studyai.db")

def init_db():
    Path(DB_DIR).mkdir(parents=True, exist_ok=True)
    print(f"📂 База данных будет здесь: {DB_PATH}")
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            joined_date TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            time TEXT,
            days TEXT,
            message_text TEXT
        )
    """)
    conn.commit()
    conn.close()

def add_user(user_id: int, username: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "INSERT OR IGNORE INTO users (user_id, username) VALUES (?, ?)", 
        (user_id, username)
    )
    conn.commit()
    conn.close()

def add_notification(user_id: int, time: str, days: str, message_text: str):
    encrypted_message = encrypt(message_text)
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO notifications (user_id, time, days, message_text) VALUES (?, ?, ?, ?)",
        (user_id, time, days, encrypted_message)
    )
    conn.commit()
    conn.close()

def get_user_notifications(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id, time, days, message_text FROM notifications WHERE user_id = ?", 
        (user_id,)
    )
    rows = cursor.fetchall()
    conn.close()

    notifications = []
    for row in rows:
        notifications.append({
            "id": row[0],
            "time": row[1],
            "days": row[2],
            "message_text": decrypt(row[3])
        })
    return notifications

init_db()