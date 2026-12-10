import sqlite3
from pathlib import Path
import os
from datetime import datetime
from services.secure import encrypt, decrypt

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
            subscription TEXT DEFAULT 'free',
            ai_count INTEGER DEFAULT 0,
            photo_count INTEGER DEFAULT 0,
            notif_count INTEGER DEFAULT 0,
            last_date TEXT,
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
    today = datetime.now().strftime("%Y-%m-%d")
    cursor.execute(
        "INSERT OR IGNORE INTO users (user_id, username, subscription, ai_count, photo_count, notif_count, last_date, joined_date) VALUES (?, ?, 'free', 0, 0, 0, ?, ?)", 
        (user_id, username, today, today)
    )
    conn.commit()
    conn.close()

def _check_and_reset_day(cursor, user_id):
    today = datetime.now().strftime("%Y-%m-%d")
    cursor.execute("SELECT last_date FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    if row and row[0] != today:
        cursor.execute("UPDATE users SET ai_count = 0, photo_count = 0, last_date = ? WHERE user_id = ?", (today, user_id))

def check_and_use_limit(user_id: int, limit_type: str) -> tuple[bool, str]:
    """
    Проверяет лимиты пользователя.
    limit_type: 'ai', 'photo', 'notif'
    Лимиты:
    - free: 3 AI, 3 фото, 1 уведомление
    - medium: 10 AI, 8 фото, 3 уведомления
    - pro: 30 AI, 15 фото, 8 уведомлений
    - max: безлимит
    """
    limits = {
        'free':   {'ai': 3,  'photo': 3,  'notif': 1},
        'medium': {'ai': 10, 'photo': 8,  'notif': 3},
        'pro':    {'ai': 30, 'photo': 15, 'notif': 8},
        'max':    {'ai': 999999, 'photo': 999999, 'notif': 999999}
    }

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    _check_and_reset_day(cursor, user_id)

    cursor.execute("SELECT subscription, ai_count, photo_count, notif_count FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        return False, "Пользователь не найден."

    sub, ai_c, photo_c, notif_c = row
    sub = sub.lower() if sub in limits else 'free'
    user_limits = limits[sub]

    if limit_type == 'ai':
        if ai_c >= user_limits['ai']:
            conn.close()
            return False, f"⚠️ <b>Лимит текстовых запросов исчерпан!</b>\nТвой тариф <b>{sub.upper()}</b> позволяет делать до {user_limits['ai']} запросов ИИ в день."
        cursor.execute("UPDATE users SET ai_count = ai_count + 1 WHERE user_id = ?", (user_id,))

    elif limit_type == 'photo':
        if photo_c >= user_limits['photo']:
            conn.close()
            return False, f"⚠️ <b>Лимит разбора фото исчерпан!</b>\nТвой тариф <b>{sub.upper()}</b> позволяет разбирать до {user_limits['photo']} фото в день."
        cursor.execute("UPDATE users SET photo_count = photo_count + 1 WHERE user_id = ?", (user_id,))

    elif limit_type == 'notif':
        cursor.execute("SELECT COUNT(*) FROM notifications WHERE user_id = ?", (user_id,))
        active_notifs = cursor.fetchone()[0]
        if active_notifs >= user_limits['notif']:
            conn.close()
            return False, f"⚠️ <b>Лимит уведомлений исчерпан!</b>\nТвой тариф <b>{sub.upper()}</b> позволяет хранить до {user_limits['notif']} активных уведомлений."

    conn.commit()
    conn.close()
    return True, ""

def get_user_info(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    _check_and_reset_day(cursor, user_id)
    conn.commit()
    cursor.execute("SELECT subscription, ai_count, photo_count, notif_count FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    conn.close()
    return row

def set_user_subscription(user_id: int, sub_name: str) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET subscription = ? WHERE user_id = ?", (sub_name.lower(), user_id))
    updated = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return updated

def add_notification(user_id: int, time: str, days: str, message_text: str):
    encrypted_message = encrypt(message_text)
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO notifications (user_id, time, days, message_text) VALUES (?, ?, ?, ?)",
        (user_id, time, days, encrypted_message)
    )
    cursor.execute(
        "UPDATE users SET notif_count = (SELECT COUNT(*) FROM notifications WHERE user_id = ?) WHERE user_id = ?",
        (user_id, user_id)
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

def get_all_notifications():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT id, user_id, time, days, message_text FROM notifications")
    rows = cursor.fetchall()
    conn.close()

    notifications = []
    for row in rows:
        notifications.append({
            "id": row[0],
            "user_id": row[1],
            "time": row[2],
            "days": row[3],
            "message_text": decrypt(row[4])
        })
    return notifications

def delete_notification(notification_id: int, user_id: int) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    # Удаляем только если уведомление принадлежит этому пользователю
    cursor.execute("DELETE FROM notifications WHERE id = ? AND user_id = ?", (notification_id, user_id))
    rows_affected = cursor.rowcount
    if rows_affected > 0:
        cursor.execute(
            "UPDATE users SET notif_count = (SELECT COUNT(*) FROM notifications WHERE user_id = ?) WHERE user_id = ?",
            (user_id, user_id)
        )
    conn.commit()
    conn.close()
    return rows_affected > 0

init_db()