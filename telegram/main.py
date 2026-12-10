import asyncio
import html
import logging
import os
from datetime import datetime, timedelta, timezone
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from dotenv import load_dotenv
from pathlib import Path

# Загружаем переменные окружения
load_dotenv(Path(__file__).resolve().parent.parent / ".env")
TOKEN = os.getenv("BOT_TOKEN")

from telegram.handlers import router
from database.db import init_db, get_all_notifications

# Простой веб-сервер для Render (чтобы сервис не засыпал и проходил проверку порта)
async def handle(request):
    return web.Response(text="StudyAI Bot is running!")

async def web_server():
    app = web.Application()
    app.router.add_get("/", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    print(f"🌐 Веб-сервер запущен на порту {port}")

WEEKDAY_ALIASES = {
    "пн": "1", "вт": "2", "ср": "3", "чт": "4",
    "пт": "5", "сб": "6", "вс": "7",
}

def _is_notification_day(days: str, weekday_1_to_7: int) -> bool:
    """Проверяет, подходит ли день недели (1=ПН ... 7=ВС) под расписание."""
    if not days:
        return False
    normalized = days.strip().lower()
    if normalized in {"everyday", "каждый день", "ежедневно"}:
        return True

    tokens = {
        WEEKDAY_ALIASES.get(token.strip(), token.strip())
        for token in normalized.replace(";", ",").replace(" ", ",").split(",")
        if token.strip()
    }
    return "everyday" in tokens or str(weekday_1_to_7) in tokens

# Фоновый планировщик уведомлений
async def notification_scheduler(bot: Bot):
    print("⏰ Планировщик уведомлений запущен!")
    last_sent_by_notif: dict[int, str] = {}
    while True:
        try:
            utc_now = datetime.now(timezone.utc)
            notifications = get_all_notifications()
            active_ids = {n["id"] for n in notifications}
            for stale_id in list(last_sent_by_notif.keys()):
                if stale_id not in active_ids:
                    del last_sent_by_notif[stale_id]

            for notif in notifications:
                tz_offset = notif.get("timezone_offset", 3)
                user_now = utc_now + timedelta(hours=tz_offset)
                minute_key = user_now.strftime("%Y-%m-%d %H:%M")
                if last_sent_by_notif.get(notif["id"]) == minute_key:
                    continue

                current_time = user_now.strftime("%H:%M")
                # День недели: 1 (ПН) - 7 (ВС)
                current_day = user_now.weekday() + 1

                if notif["time"] == current_time and _is_notification_day(notif["days"], current_day):
                    last_sent_by_notif[notif["id"]] = minute_key
                    try:
                        safe_text = html.escape(notif["message_text"])
                        await bot.send_message(
                            chat_id=notif["user_id"],
                            text=f"🔔 <b>Напоминание от StudyAI:</b>\n\n{safe_text}",
                            parse_mode=ParseMode.HTML
                        )
                        logging.info(f"Уведомление #{notif['id']} успешно отправлено пользователю {notif['user_id']}")
                    except Exception as e:
                        logging.error(f"Не удалось отправить уведомление {notif['id']}: {e}")

        except Exception as e:
            logging.error(f"Ошибка в планировщике уведомлений: {e}")

        # Спим до начала следующей минуты
        now_sec = datetime.now(timezone.utc).second
        sleep_seconds = max(1, 60 - now_sec)
        await asyncio.sleep(sleep_seconds)

async def main():
    if not TOKEN:
        print("❌ Ошибка: BOT_TOKEN не найден в переменных окружения!")
        return

    logging.basicConfig(level=logging.INFO)
    
    # Инициализируем базу данных
    init_db()
    
    bot = Bot(token=TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    
    dp.include_router(router)
    
    # Запускаем веб-сервер и фоновый планировщик уведомлений
    await web_server()
    asyncio.create_task(notification_scheduler(bot))
    
    print("🤖 Бот StudyAI успешно запущен и готов к работе!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())