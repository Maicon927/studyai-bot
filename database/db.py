import sqlite3
from pathlib import Path
import os
from datetime import datetime, timedelta, timezone
from services.secure import encrypt, decrypt

BASE_DIR = Path(__file__).resolve().parent.parent
if os.path.exists("E:/Main"):
    DB_DIR = Path("E:/Main")
else:
    DB_DIR = BASE_DIR

DB_PATH = str(DB_DIR / "studyai.db")

LIMITS = {
    'free':   {'ai': 3,      'photo': 3,      'notif': 1},
    'medium': {'ai': 10,     'photo': 8,      'notif': 3},
    'pro':    {'ai': 30,     'photo': 15,     'notif': 8},
    'max':    {'ai': 999999, 'photo': 999999, 'notif': 999999},
}

DEFAULT_TZ_OFFSET = 3

def _today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")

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
            joined_date TEXT,
            sub_expires TEXT,
            timezone_offset INTEGER DEFAULT 3,
            invited_by INTEGER,
            referrals_count INTEGER DEFAULT 0,
            bonus_ai INTEGER DEFAULT 0
        )
    """)

    # Мягкая миграция для уже существующей БД
    cursor.execute("PRAGMA table_info(users)")
    existing_cols = {row[1] for row in cursor.fetchall()}
    migrations = {
        "sub_expires": "TEXT",
        "timezone_offset": f"INTEGER DEFAULT {DEFAULT_TZ_OFFSET}",
        "invited_by": "INTEGER",
        "referrals_count": "INTEGER DEFAULT 0",
        "bonus_ai": "INTEGER DEFAULT 0",
    }
    for col, col_type in migrations.items():
        if col not in existing_cols:
            cursor.execute(f"ALTER TABLE users ADD COLUMN {col} {col_type}")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            time TEXT,
            days TEXT,
            message_text TEXT,
            is_active INTEGER DEFAULT 1
        )
    """)
    cursor.execute("PRAGMA table_info(notifications)")
    notif_cols = {row[1] for row in cursor.fetchall()}
    if "is_active" not in notif_cols:
        cursor.execute("ALTER TABLE notifications ADD COLUMN is_active INTEGER DEFAULT 1")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS chat_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            role TEXT,
            content TEXT,
            created_at TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            plan TEXT,
            stars_amount INTEGER,
            charge_id TEXT,
            created_at TEXT
        )
    """)
    conn.commit()
    conn.close()

def add_user(user_id: int, username: str | None, invited_by: int | None = None) -> bool:
    """Добавляет пользователя, если его ещё нет. Возвращает True для нового пользователя."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT 1 FROM users WHERE user_id = ?", (user_id,))
    exists = cursor.fetchone() is not None
    if exists:
        if username is not None:
            cursor.execute("UPDATE users SET username = ? WHERE user_id = ?", (username, user_id))
            conn.commit()
        conn.close()
        return False

    today = _today_str()
    valid_referrer = None
    initial_bonus = 0
    if invited_by and invited_by != user_id:
        cursor.execute("SELECT 1 FROM users WHERE user_id = ?", (invited_by,))
        if cursor.fetchone():
            valid_referrer = invited_by
            initial_bonus = 2

    cursor.execute(
        """
        INSERT INTO users (
            user_id, username, subscription, ai_count, photo_count, notif_count,
            last_date, joined_date, timezone_offset, invited_by, referrals_count, bonus_ai
        ) VALUES (?, ?, 'free', 0, 0, 0, ?, ?, ?, ?, 0, ?)
        """,
        (user_id, username, today, today, DEFAULT_TZ_OFFSET, valid_referrer, initial_bonus)
    )
    if valid_referrer:
        cursor.execute(
            "UPDATE users SET referrals_count = COALESCE(referrals_count, 0) + 1, bonus_ai = COALESCE(bonus_ai, 0) + 3 WHERE user_id = ?",
            (valid_referrer,)
        )
    conn.commit()
    conn.close()
    return True

def _check_and_reset_day(cursor, user_id: int):
    today = _today_str()
    cursor.execute("SELECT last_date, subscription, sub_expires FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    if not row:
        return
    last_date, sub, sub_expires = row
    if last_date != today:
        cursor.execute("UPDATE users SET ai_count = 0, photo_count = 0, last_date = ? WHERE user_id = ?", (today, user_id))
    if sub and sub.lower() != 'free' and sub_expires and today > sub_expires:
        cursor.execute("UPDATE users SET subscription = 'free', sub_expires = NULL WHERE user_id = ?", (user_id,))

def check_and_use_limit(user_id: int, limit_type: str) -> tuple[bool, str]:
    """
    Проверяет и списывает лимит пользователя ('ai', 'photo', 'notif').
    При нехватке дневных запросов ИИ использует бонусные запросы (bonus_ai).
    """
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    _check_and_reset_day(cursor, user_id)

    cursor.execute(
        "SELECT subscription, ai_count, photo_count, notif_count, COALESCE(bonus_ai, 0) FROM users WHERE user_id = ?",
        (user_id,)
    )
    row = cursor.fetchone()
    if not row:
        conn.close()
        return False, "Пользователь не найден."

    sub, ai_c, photo_c, _, bonus_ai = row
    sub = sub.lower() if sub and sub.lower() in LIMITS else 'free'
    user_limits = LIMITS[sub]

    if limit_type == 'ai':
        if ai_c >= user_limits['ai']:
            if bonus_ai > 0:
                cursor.execute("UPDATE users SET bonus_ai = COALESCE(bonus_ai, 0) - 1 WHERE user_id = ?", (user_id,))
            else:
                conn.close()
                return False, (
                    f"⚠️ <b>Лимит текстовых запросов исчерпан!</b>\n"
                    f"Твой тариф <b>{sub.upper()}</b> позволяет делать до {user_limits['ai']} запросов ИИ в день.\n"
                    f"💡 Приглашай друзей или обнови тариф в разделе «⭐ Подписка»."
                )
        else:
            cursor.execute("UPDATE users SET ai_count = ai_count + 1 WHERE user_id = ?", (user_id,))

    elif limit_type == 'photo':
        if photo_c >= user_limits['photo']:
            conn.close()
            return False, (
                f"⚠️ <b>Лимит разбора фото исчерпан!</b>\n"
                f"Твой тариф <b>{sub.upper()}</b> позволяет разбирать до {user_limits['photo']} фото в день."
            )
        cursor.execute("UPDATE users SET photo_count = photo_count + 1 WHERE user_id = ?", (user_id,))

    elif limit_type == 'notif':
        cursor.execute("SELECT COUNT(*) FROM notifications WHERE user_id = ?", (user_id,))
        active_notifs = cursor.fetchone()[0]
        if active_notifs >= user_limits['notif']:
            conn.close()
            return False, (
                f"⚠️ <b>Лимит уведомлений исчерпан!</b>\n"
                f"Твой тариф <b>{sub.upper()}</b> позволяет хранить до {user_limits['notif']} активных уведомлений."
            )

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

def get_user_details(user_id: int) -> dict | None:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    _check_and_reset_day(cursor, user_id)
    conn.commit()
    cursor.execute(
        """
        SELECT subscription, ai_count, photo_count, notif_count,
               COALESCE(bonus_ai, 0), sub_expires, COALESCE(timezone_offset, ?),
               COALESCE(referrals_count, 0)
        FROM users WHERE user_id = ?
        """,
        (DEFAULT_TZ_OFFSET, user_id)
    )
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    return {
        "subscription": (row[0] or "free").lower(),
        "ai_count": row[1] or 0,
        "photo_count": row[2] or 0,
        "notif_count": row[3] or 0,
        "bonus_ai": row[4] or 0,
        "sub_expires": row[5],
        "timezone_offset": row[6] if row[6] is not None else DEFAULT_TZ_OFFSET,
        "referrals_count": row[7] or 0,
    }

def set_user_subscription(user_id: int, sub_name: str, days: int | None = None) -> bool:
    sub_lower = sub_name.lower()
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT subscription, sub_expires FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        return False

    if sub_lower == 'free' or days is None:
        new_expires = None
    else:
        today = datetime.now(timezone.utc).date()
        base_date = today
        current_sub, current_expires = row
        if current_sub and current_sub.lower() == sub_lower and current_expires:
            try:
                exp_date = datetime.strptime(current_expires, "%Y-%m-%d").date()
                if exp_date > today:
                    base_date = exp_date
            except ValueError:
                pass
        new_expires = (base_date + timedelta(days=days)).strftime("%Y-%m-%d")

    cursor.execute(
        "UPDATE users SET subscription = ?, sub_expires = ? WHERE user_id = ?",
        (sub_lower, new_expires, user_id)
    )
    updated = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return updated

def set_user_timezone(user_id: int, offset_hours: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET timezone_offset = ? WHERE user_id = ?", (offset_hours, user_id))
    conn.commit()
    conn.close()

def add_notification(user_id: int, time: str, days: str, message_text: str):
    encrypted_message = encrypt(message_text)
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO notifications (user_id, time, days, message_text, is_active) VALUES (?, ?, ?, ?, 1)",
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
        "SELECT id, time, days, message_text, COALESCE(is_active, 1) FROM notifications WHERE user_id = ? ORDER BY id ASC",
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
            "message_text": decrypt(row[3]),
            "is_active": bool(row[4]),
        })
    return notifications

def get_notification_by_id(notification_id: int, user_id: int) -> dict | None:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id, time, days, message_text, COALESCE(is_active, 1) FROM notifications WHERE id = ? AND user_id = ?",
        (notification_id, user_id)
    )
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    return {
        "id": row[0],
        "time": row[1],
        "days": row[2],
        "message_text": decrypt(row[3]),
        "is_active": bool(row[4]),
    }

def toggle_notification(notification_id: int, user_id: int) -> bool | None:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT COALESCE(is_active, 1) FROM notifications WHERE id = ? AND user_id = ?",
        (notification_id, user_id)
    )
    row = cursor.fetchone()
    if not row:
        conn.close()
        return None
    new_state = 0 if row[0] else 1
    cursor.execute(
        "UPDATE notifications SET is_active = ? WHERE id = ? AND user_id = ?",
        (new_state, notification_id, user_id)
    )
    conn.commit()
    conn.close()
    return bool(new_state)

def update_notification_time(notification_id: int, user_id: int, new_time: str) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE notifications SET time = ? WHERE id = ? AND user_id = ?",
        (new_time, notification_id, user_id)
    )
    updated = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return updated

def update_notification_text(notification_id: int, user_id: int, new_text: str) -> bool:
    encrypted_message = encrypt(new_text)
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE notifications SET message_text = ? WHERE id = ? AND user_id = ?",
        (encrypted_message, notification_id, user_id)
    )
    updated = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return updated

def get_all_notifications():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT n.id, n.user_id, n.time, n.days, n.message_text, COALESCE(u.timezone_offset, ?)
        FROM notifications n
        LEFT JOIN users u ON n.user_id = u.user_id
        WHERE COALESCE(n.is_active, 1) = 1
        """,
        (DEFAULT_TZ_OFFSET,)
    )
    rows = cursor.fetchall()
    conn.close()

    notifications = []
    for row in rows:
        notifications.append({
            "id": row[0],
            "user_id": row[1],
            "time": row[2],
            "days": row[3],
            "message_text": decrypt(row[4]),
            "timezone_offset": row[5] if row[5] is not None else DEFAULT_TZ_OFFSET,
        })
    return notifications

def delete_notification(notification_id: int, user_id: int) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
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

def add_chat_message(user_id: int, role: str, content: str, max_messages: int = 10):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    now_iso = datetime.now(timezone.utc).isoformat()
    cursor.execute(
        "INSERT INTO chat_history (user_id, role, content, created_at) VALUES (?, ?, ?, ?)",
        (user_id, role, content, now_iso)
    )
    cursor.execute(
        """
        DELETE FROM chat_history
        WHERE user_id = ? AND id NOT IN (
            SELECT id FROM chat_history WHERE user_id = ? ORDER BY id DESC LIMIT ?
        )
        """,
        (user_id, user_id, max_messages)
    )
    conn.commit()
    conn.close()

def get_chat_history(user_id: int, limit: int = 8) -> list[dict]:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT role, content FROM chat_history WHERE user_id = ? ORDER BY id DESC LIMIT ?",
        (user_id, limit)
    )
    rows = cursor.fetchall()
    conn.close()
    rows.reverse()
    return [{"role": row[0], "content": row[1]} for row in rows]

def clear_chat_history(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM chat_history WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()

def record_payment(user_id: int, plan: str, stars_amount: int, charge_id: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    now_iso = datetime.now(timezone.utc).isoformat()
    cursor.execute(
        "INSERT INTO payments (user_id, plan, stars_amount, charge_id, created_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, plan, stars_amount, charge_id, now_iso)
    )
    conn.commit()
    conn.close()

def get_bot_stats() -> dict:
    today = _today_str()
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM users")
    total_users = cursor.fetchone()[0]
    cursor.execute(
        "SELECT COUNT(*) FROM users WHERE subscription != 'free' AND (sub_expires IS NULL OR sub_expires >= ?)",
        (today,)
    )
    paid_users = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM users WHERE last_date = ?", (today,))
    active_today = cursor.fetchone()[0]
    cursor.execute("SELECT COALESCE(SUM(ai_count), 0), COALESCE(SUM(photo_count), 0) FROM users WHERE last_date = ?", (today,))
    ai_today, photos_today = cursor.fetchone()
    cursor.execute("SELECT COUNT(*) FROM notifications")
    total_notifications = cursor.fetchone()[0]
    cursor.execute("SELECT COALESCE(SUM(stars_amount), 0) FROM payments")
    total_stars = cursor.fetchone()[0]
    conn.close()
    return {
        "total_users": total_users,
        "paid_users": paid_users,
        "active_today": active_today,
        "ai_today": ai_today,
        "photos_today": photos_today,
        "total_notifications": total_notifications,
        "total_stars": total_stars,
    }

def get_all_user_ids() -> list[int]:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT user_id FROM users")
    rows = cursor.fetchall()
    conn.close()
    return [row[0] for row in rows]

init_db()