import sqlite3
from pathlib import Path
from cryptography.fernet import Fernet
import os
from dotenv import load_dotenv

# Загружаем ключи шифрования из корня проекта
load_dotenv(Path(__file__).resolve().parent.parent / ".env")
key = os.getenv("ENCRYPTION_KEY")
if not key:
    key = Fernet.generate_key()
cipher = Fernet(key)

def encrypt(text: str) -> str:
    return cipher.encrypt(text.encode()).decode()

def decrypt(token: str) -> str:
    return cipher.decrypt(token.encode()).decode()

# Умный выбор пути: на Render (или если диска E нет) сохраняем в корень проекта
BASE_DIR = Path(__file__).resolve().parent.parent
if os.path.exists("E:/Main"):
    DB_DIR = Path("E:/Main")
else:
    DB_DIR = BASE_DIR

DB_PATH = str(DB_DIR / "studyai.db")

def init_db():
    # Создаем папку, если её ещё нет
    Path(DB_DIR).mkdir(parents=True, exist_ok=True)
    
    print(f"📂 База данных будет здесь: {DB_PATH}")
    
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    # Таблица пользователей
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            joined_date TEXT
        )
    """)
    
    # Таблица настроек уведомлений (текст хранится в зашифрованном виде)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            time TEXT,          -- Время (например, "18:00")
            days TEXT,          -- Дни (например, "1,3,5")
            message_text TEXT   -- Зашифрованный текст уведомления
        )
    """)
    
    conn.commit()
    conn.close()

def add_user(user_id: int, username: str):
    """Добавляет пользователя в базу данных при первом запуске"""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "INSERT OR IGNORE INTO users (user_id, username) VALUES (?, ?)", 
        (user_id, username)
    )
    conn.commit()
    conn.close()

def add_notification(user_id: int, time: str, days: str, message_text: str):
    """Сохраняет уведомление, автоматически шифруя его текст"""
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
    """Достает уведомления из базы и расшифровывает их текст"""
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

# Создаем таблицы при первом импорте модуля
init_db()