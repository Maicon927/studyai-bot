import html
import io
import os
import re
from pathlib import Path
from dotenv import load_dotenv
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramBadRequest

from google import genai
from google.genai import types

from telegram.keyboards import main_keyboard, menu_keyboard
from telegram.states import NotificationStates, AIStates

from database.db import (
    add_user, add_notification, get_user_notifications,
    check_and_use_limit, get_user_info, set_user_subscription,
    delete_notification
)

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

router = Router()

# Твой уникальный администраторский ID
ADMIN_ID = 8934915533

MODEL_NAME = "gemini-3.5-flash-lite"
_ai_client = None

def get_ai_client() -> genai.Client:
    """Лениво создает клиент Gemini, чтобы импорт модуля не падал без ключа."""
    global _ai_client
    if _ai_client is None:
        api_key = os.getenv("AI_API_KEY")
        if not api_key:
            raise RuntimeError("AI_API_KEY не задан в .env")
        _ai_client = genai.Client(api_key=api_key)
    return _ai_client

SYSTEM_QA = (
    "Ты — StudyAI, точный учебный помощник для школьников и студентов. "
    "НИКОГДА не здоровайся (не пиши 'Привет', 'Здравствуй' и т.д.) и не используй вступительные фразы. "
    "Сразу переходи к сути вопроса, объясняй сложные темы простым языком. "
)

SYSTEM_SUMMARIZE = (
    "Ты — эксперт по составлению учебных конспектов. "
    "НИКОГДА не здоровайся и не пиши вступлений. Сразу выдавай четкую выжимку по структуре"
)

SYSTEM_PHOTO_SOLVER = (
    "Ты — StudyAI, точный учебный помощник и репетитор для школьников и студентов. "
    "НИКОГДА не здоровайся и не пиши вступительных фраз. "
    "Пользователь прислал фото с заданием. Внимательно изучи его, объясни суть простым языком "
    "и помоги решить задачу шаг за шаг."
)

MENU_BUTTONS = {
    "📂 Меню", "🔙 Назад в главное меню", "👤 Профиль",
    "⭐ Подписка", "🤖 Задать вопрос", "📝 Сократить текст",
    "📷 Разобрать фото", "🔔 Мои уведомления", "🔕 Мои уведомления",
    "➕ Добавить уведомление"
}

WEEKDAY_MAP = {
    "пн": "1", "вт": "2", "ср": "3", "чт": "4",
    "пт": "5", "сб": "6", "вс": "7",
}

def _ensure_user(message: Message):
    """Гарантирует, что пользователь записан в базу даже без /start."""
    if message.from_user:
        add_user(message.from_user.id, message.from_user.username)

def _parse_notification_time(raw: str) -> str | None:
    match = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", raw.strip())
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    return f"{hour:02d}:{minute:02d}"

def _parse_notification_days(raw: str) -> str | None:
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    if cleaned in {"everyday", "каждый день", "ежедневно"}:
        return "everyday"

    tokens = [t.strip() for t in cleaned.replace(";", ",").replace(" ", ",").split(",") if t.strip()]
    if not tokens:
        return None

    parsed = []
    for token in tokens:
        mapped = WEEKDAY_MAP.get(token, token)
        if mapped == "everyday":
            return "everyday"
        if mapped not in {"1", "2", "3", "4", "5", "6", "7"}:
            return None
        if mapped not in parsed:
            parsed.append(mapped)

    parsed.sort(key=int)
    return ",".join(parsed)

def _format_gemini_html(text: str) -> str:
    """Безопасно переводит базовый Markdown Gemini в Telegram HTML."""
    placeholders: list[str] = []

    def _stash(html_fragment: str) -> str:
        idx = len(placeholders)
        placeholders.append(html_fragment)
        return f"\x00PH{idx}\x00"

    text = text.replace("\r\n", "\n")
    text = re.sub(
        r"```(?:\w+)?\n?(.*?)```",
        lambda m: _stash(f"<pre><code>{html.escape(m.group(1).strip())}</code></pre>"),
        text,
        flags=re.DOTALL,
    )
    text = re.sub(
        r"`([^`\n]+)`",
        lambda m: _stash(f"<code>{html.escape(m.group(1))}</code>"),
        text,
    )
    text = html.escape(text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text, flags=re.DOTALL)

    for idx, fragment in enumerate(placeholders):
        text = text.replace(f"\x00PH{idx}\x00", fragment)
    return text

def _split_text(text: str, max_len: int = 3500) -> list[str]:
    if len(text) <= max_len:
        return [text]
    chunks = []
    remaining = text
    while len(remaining) > max_len:
        split_at = remaining.rfind("\n", 0, max_len)
        if split_at <= 0:
            split_at = remaining.rfind(" ", 0, max_len)
        if split_at <= 0:
            split_at = max_len
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks

async def _send_ai_response(message: Message, raw_text: str | None, reply_markup=None):
    text = (raw_text or "").strip()
    if not text:
        await message.answer(
            "⚠️ ИИ вернул пустой ответ. Попробуй переформулировать запрос.",
            reply_markup=reply_markup,
        )
        return

    chunks = _split_text(text)
    for i, chunk in enumerate(chunks):
        markup = reply_markup if i == len(chunks) - 1 else None
        formatted = _format_gemini_html(chunk)
        try:
            await message.answer(formatted, reply_markup=markup, parse_mode="HTML")
        except TelegramBadRequest:
            await message.answer(chunk, reply_markup=markup, parse_mode=None)

@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    _ensure_user(message)
    safe_name = html.escape(message.from_user.first_name or "друг")
    await message.answer(
        f"Привет, <b>{safe_name}</b>! Я StudyAI — твой умный помощник для учебы.\n"
        "Выбери нужный раздел в меню 👇",
        reply_markup=main_keyboard,
        parse_mode="HTML"
    )

@router.message(Command("setsub"))
async def change_subscription(message: Message):
    # Проверка прав администратора
    if message.from_user.id != ADMIN_ID:
        await message.answer("❌ У тебя нет прав на выполнение этой команды.")
        return

    valid_subs = {"free", "medium", "pro", "max"}
    args = (message.text or "").split()

    if len(args) == 2 and args[1].lower() in valid_subs:
        target_id = message.from_user.id
        new_sub = args[1].lower()
    elif len(args) >= 3 and args[2].lower() in valid_subs:
        try:
            target_id = int(args[1])
        except ValueError:
            await message.answer("❌ ID пользователя должен быть числом. Пример: <code>/setsub 123456789 pro</code>", parse_mode="HTML")
            return
        new_sub = args[2].lower()
    else:
        await message.answer(
            "Использование:\n"
            "• <code>/setsub pro</code> — сменить тариф себе\n"
            "• <code>/setsub 123456789 pro</code> — сменить тариф пользователю по ID\n\n"
            "Доступные тарифы: <code>free</code>, <code>medium</code>, <code>pro</code>, <code>max</code>",
            parse_mode="HTML"
        )
        return

    updated = set_user_subscription(target_id, new_sub)
    if not updated:
        await message.answer(f"⚠️ Пользователь с ID <code>{target_id}</code> не найден в базе (он ещё не запускал бота).", parse_mode="HTML")
        return

    if target_id == message.from_user.id:
        await message.answer(f"✅ Твой тариф успешно изменен на: <b>{new_sub.upper()}</b>", parse_mode="HTML")
    else:
        await message.answer(f"✅ Тариф пользователя <code>{target_id}</code> изменен на: <b>{new_sub.upper()}</b>", parse_mode="HTML")

@router.message(F.text == "📂 Меню")
async def open_menu(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("📁 <b>Главное меню функций:</b>\nВыбери, что хочешь сделать:", reply_markup=menu_keyboard, parse_mode="HTML")

@router.message(F.text == "🔙 Назад в главное меню")
async def back_to_main(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Ты вернулся в главное меню.", reply_markup=main_keyboard)

@router.message(F.text == "👤 Профиль")
async def show_profile(message: Message, state: FSMContext):
    await state.clear()
    _ensure_user(message)
    user = message.from_user
    notifications = get_user_notifications(user.id)
    user_data = get_user_info(user.id)
    
    sub = user_data[0].upper() if user_data else "FREE"
    ai_c = user_data[1] if user_data else 0
    photo_c = user_data[2] if user_data else 0
    safe_name = html.escape(user.first_name or "Ученик")

    profile_text = (
        f"👤 <b>Твой профиль:</b>\n\n"
        f"🆔 ID: <code>{user.id}</code>\n"
        f"📛 Имя: <b>{safe_name}</b>\n"
        f"⭐ Тариф: <b>{sub}</b>\n"
        f"🤖 Запросов ИИ сегодня: <b>{ai_c}</b>\n"
        f"📷 Фото разобрано сегодня: <b>{photo_c}</b>\n"
        f"🔔 Активных уведомлений: <b>{len(notifications)}</b>"
    )
    await message.answer(profile_text, parse_mode="HTML")

@router.message(F.text == "⭐ Подписка")
async def show_subscription(message: Message, state: FSMContext):
    await state.clear()
    _ensure_user(message)
    user_data = get_user_info(message.from_user.id)
    sub = user_data[0].lower() if user_data else "free"

    tariffs_info = (
        "⭐ <b>Управление подпиской и лимиты:</b>\n\n"
        f"Твой текущий тариф: <b>{sub.upper()}</b>\n\n"
        "<b>📋 Доступные тарифы:</b>\n"
        "• <b>Free:</b> 3 запроса ИИ, 3 фото, 1 уведомление\n"
        "• <b>Medium:</b> 10 запросов ИИ, 8 фото, 3 уведомления\n"
        "• <b>Pro:</b> 30 запросов ИИ, 15 фото, 8 уведомлений\n"
        "• <b>Max:</b> Безлимит (все лимиты сняты 🚀)\n\n"
        "💬 Для смены тарифа обратись к администратору."
    )
    await message.answer(tariffs_info, parse_mode="HTML")

# --- ИИ-РЕЖИМЫ (КНОПКИ) ---

@router.message(F.text == "🤖 Задать вопрос")
async def ai_question_prompt(message: Message, state: FSMContext):
    await state.set_state(AIStates.waiting_for_question)
    await message.answer("🤖 Напиши свой вопрос по учебе, и я подробно на него отвечу!")

@router.message(F.text == "📝 Сократить текст")
async def ai_summarize_prompt(message: Message, state: FSMContext):
    await state.set_state(AIStates.waiting_for_summarize)
    await message.answer("📝 Отправь длинный текст лекции или параграфа, и я сделаю из него краткую шпаргалку.")

@router.message(F.text == "📷 Разобрать фото")
async def ai_photo_prompt(message: Message, state: FSMContext):
    await state.set_state(AIStates.waiting_for_photo)
    await message.answer("📷 Отправь фото страницы учебника, задачи или примера, и я помогу тебе во всем разобраться!")

# --- БЛОК УВЕДОМЛЕНИЙ ---

@router.message(F.text.in_({"🔔 Мои уведомления", "🔕 Мои уведомления"}))
async def show_notifications(message: Message, state: FSMContext):
    await state.clear()
    _ensure_user(message)
    notifications = get_user_notifications(message.from_user.id)
    if not notifications:
        await message.answer("У тебя пока нет настроенных уведомлений.")
        return
    
    await message.answer("📋 <b>Твои активные уведомления:</b>", parse_mode="HTML")
    for notif in notifications:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🗑 Удалить", callback_data=f"del_notif_{notif['id']}")]
        ])
        
        text = (
            f"🆔 ID: <code>{notif['id']}</code>\n"
            f"⏰ Время: <code>{html.escape(notif['time'])}</code>\n"
            f"📅 Дни: <code>{html.escape(notif['days'])}</code>\n"
            f"💬 Текст: {html.escape(notif['message_text'])}"
        )
        await message.answer(text, parse_mode="HTML", reply_markup=keyboard)

@router.callback_query(F.data.startswith("del_notif_"))
async def process_delete_notification(callback: CallbackQuery):
    notif_id = int(callback.data.split("_")[2])
    user_id = callback.from_user.id
    
    success = delete_notification(notif_id, user_id)
    
    if success:
        await callback.message.edit_text("✅ Уведомление успешно удалено!")
    else:
        await callback.answer("⚠️ Не удалось найти это уведомление.", show_alert=True)
    
    await callback.answer()

@router.message(F.text == "➕ Добавить уведомление")
async def start_notification_creation(message: Message, state: FSMContext):
    _ensure_user(message)
    allowed, err_msg = check_and_use_limit(message.from_user.id, 'notif')
    if not allowed:
        await state.clear()
        await message.answer(err_msg, parse_mode="HTML", reply_markup=menu_keyboard)
        return

    await message.answer("Введи текст для уведомления, которое хочешь получать:")
    await state.set_state(NotificationStates.waiting_for_text)

@router.message(NotificationStates.waiting_for_text)
async def process_notification_text(message: Message, state: FSMContext):
    if not message.text or not message.text.strip():
        await message.answer("⚠️ Пожалуйста, отправь именно текстовое сообщение для напоминания.")
        return
    await state.update_data(message_text=message.text.strip())
    await message.answer("Отлично! Теперь введи время отправки в формате ЧЧ:ММ (например, <code>18:00</code>):", parse_mode="HTML")
    await state.set_state(NotificationStates.waiting_for_time)

@router.message(NotificationStates.waiting_for_time)
async def process_notification_time(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("⚠️ Введи время текстом в формате ЧЧ:ММ (например, <code>18:00</code>):", parse_mode="HTML")
        return
    parsed_time = _parse_notification_time(message.text)
    if not parsed_time:
        await message.answer("⚠️ Неверный формат времени. Напиши в формате ЧЧ:ММ, например <code>08:30</code> или <code>18:00</code>.", parse_mode="HTML")
        return
    await state.update_data(time=parsed_time)
    await message.answer("В какие дни отправлять? Укажи цифры 1–7 через запятую (1 = ПН, 7 = ВС), например <code>1,3,5</code> или <code>everyday</code>:", parse_mode="HTML")
    await state.set_state(NotificationStates.waiting_for_days)

@router.message(NotificationStates.waiting_for_days)
async def process_notification_days(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("⚠️ Укажи дни текстом, например <code>1,3,5</code> или <code>everyday</code>:", parse_mode="HTML")
        return
    parsed_days = _parse_notification_days(message.text)
    if not parsed_days:
        await message.answer("⚠️ Не понял дни недели. Введи цифры от 1 до 7 через запятую (например <code>1,3,5</code>) или <code>everyday</code>:", parse_mode="HTML")
        return

    allowed, err_msg = check_and_use_limit(message.from_user.id, 'notif')
    if not allowed:
        await state.clear()
        await message.answer(err_msg, parse_mode="HTML", reply_markup=menu_keyboard)
        return

    user_data = await state.get_data()
    add_notification(
        user_id=message.from_user.id,
        time=user_data.get("time"),
        days=parsed_days,
        message_text=user_data.get("message_text")
    )
    await state.clear()
    await message.answer(
        "✅ Уведомление успешно создано и надежно зашифровано в базе данных!",
        reply_markup=menu_keyboard
    )

# --- ОБРАБОТЧИКИ GEMINI (ТЕКСТ И ФОТО) ---

@router.message(AIStates.waiting_for_summarize, F.text)
async def handle_summarize_text(message: Message, state: FSMContext):
    if message.text in MENU_BUTTONS:
        return
    
    _ensure_user(message)
    allowed, err_msg = check_and_use_limit(message.from_user.id, 'ai')
    if not allowed:
        await state.clear()
        await message.answer(err_msg, reply_markup=menu_keyboard, parse_mode="HTML")
        return

    await message.bot.send_chat_action(chat_id=message.chat.id, action=ChatAction.TYPING)
    try:
        response = await get_ai_client().aio.models.generate_content(
            model=MODEL_NAME,
            contents=f"Сократи этот учебный материал:\n\n{message.text}",
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_SUMMARIZE,
                temperature=0.4,
            ),
        )
        await state.clear()
        await _send_ai_response(message, response.text, reply_markup=menu_keyboard)
    except Exception as e:
        await state.clear()
        await message.answer(f"⚠️ Ошибка при сокращении текста: {e}", reply_markup=menu_keyboard)

@router.message(AIStates.waiting_for_photo, F.text)
async def handle_photo_state_text_error(message: Message, state: FSMContext):
    if message.text in MENU_BUTTONS:
        return
    await message.answer("⚠️ Ты нажал «Разобрать фото», но прислал текст. Пожалуйста, отправь изображение с заданием или воспользуйся кнопкой меню.")

@router.message(AIStates.waiting_for_photo, F.photo)
async def handle_photo_with_state(message: Message, state: FSMContext):
    _ensure_user(message)
    allowed, err_msg = check_and_use_limit(message.from_user.id, 'photo')
    if not allowed:
        await state.clear()
        await message.answer(err_msg, reply_markup=menu_keyboard, parse_mode="HTML")
        return

    await message.bot.send_chat_action(chat_id=message.chat.id, action=ChatAction.TYPING)
    try:
        photo = message.photo[-1]
        buffer = io.BytesIO()
        await message.bot.download(photo, destination=buffer)
        image_bytes = buffer.getvalue()

        prompt = message.caption if message.caption else "Объясни, что изображено на фото, и помоги решить задачи или примеры шаг за шагом."

        response = await get_ai_client().aio.models.generate_content(
            model=MODEL_NAME,
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"),
                prompt
            ],
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PHOTO_SOLVER,
                temperature=0.4,
            ),
        )
        await state.clear()
        await _send_ai_response(message, response.text, reply_markup=menu_keyboard)
    except Exception as e:
        await state.clear()
        await message.answer(f"⚠️ Не удалось разобрать фото: {e}", reply_markup=menu_keyboard)

@router.message(F.text)
async def handle_ai_question(message: Message, state: FSMContext):
    if message.text in MENU_BUTTONS:
        return
    
    _ensure_user(message)
    allowed, err_msg = check_and_use_limit(message.from_user.id, 'ai')
    if not allowed:
        await state.clear()
        await message.answer(err_msg, parse_mode="HTML")
        return

    await state.clear()
    await message.bot.send_chat_action(chat_id=message.chat.id, action=ChatAction.TYPING)
    try:
        response = await get_ai_client().aio.models.generate_content(
            model=MODEL_NAME,
            contents=message.text,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_QA,
                temperature=0.7,
            ),
        )
        await _send_ai_response(message, response.text)
    except Exception as e:
        await message.answer(f"⚠️ Произошла ошибка при обращении к ИИ: {e}")