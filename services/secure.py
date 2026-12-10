import os
from pathlib import Path
from dotenv import load_dotenv
from cryptography.fernet import Fernet, InvalidToken

BASE_DIR = Path(__file__).resolve().parent.parent
DB_DIR = Path("E:/Main") if os.path.exists("E:/Main") else BASE_DIR

# Загружаем .env из корня проекта
load_dotenv(BASE_DIR / ".env")

def _load_or_create_key() -> bytes:
    """Берет ENCRYPTION_KEY из .env или сохраняет постоянный ключ локально."""
    env_key = os.getenv("ENCRYPTION_KEY")
    if env_key:
        return env_key.strip().encode("utf-8")

    key_file = DB_DIR / ".encryption_key"
    if key_file.exists():
        return key_file.read_text(encoding="utf-8").strip().encode("utf-8")

    generated_key = Fernet.generate_key()
    DB_DIR.mkdir(parents=True, exist_ok=True)
    key_file.write_text(generated_key.decode("utf-8"), encoding="utf-8")
    print("\n[ВНИМАНИЕ] ENCRYPTION_KEY не найден в .env!")
    print(f"Ключ сохранен в {key_file}. Для хостинга добавь в .env:\nENCRYPTION_KEY={generated_key.decode('utf-8')}\n")
    return generated_key

cipher = Fernet(_load_or_create_key())

def encrypt(text: str) -> str:
    """Шифрует текст перед сохранением в базу."""
    if not text:
        return ""
    return cipher.encrypt(text.encode("utf-8")).decode("utf-8")

def decrypt(encrypted_text: str) -> str:
    """Расшифровывает текст при чтении из базы."""
    if not encrypted_text:
        return ""
    try:
        return cipher.decrypt(encrypted_text.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        if encrypted_text.startswith("gAAAAA"):
            return "[Не удалось расшифровать уведомление]"
        # Если текст по какой-то причине хранился без шифрования
        return encrypted_text
    except Exception:
        return "[Не удалось расшифровать уведомление]"