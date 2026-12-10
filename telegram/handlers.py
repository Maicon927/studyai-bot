import asyncio
import html
import io
import os
import re
from pathlib import Path
from dotenv import load_dotenv
from aiogram import Router, F
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton,
    LabeledPrice, PreCheckoutQuery
)
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramBadRequest

from google import genai
from google.genai import types

from telegram.keyboards import main_keyboard, menu_keyboard, cancel_keyboard
from telegram.states import NotificationStates, AIStates, AdminStates

from database.db import (
    LIMITS, add_user, add_notification, get_user_notifications,
    get_notification_by_id, toggle_notification, update_notification_time,
    update_notification_text, check_and_use_limit, get_user_details,
    set_user_subscription, set_user_timezone, delete_notification,
    add_chat_message, get_chat_history, clear_chat_history,
    record_payment, get_bot_stats, get_all_user_ids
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

SUB_PLANS = {
    "medium": {"name": "Medium", "title": "StudyAI Medium (30 дней)", "description": "10 запросов ИИ, 8 фото в день и 3 уведомления на 30 дней", "stars": 50, "days": 30},
    "pro":    {"name": "Pro",    "title": "StudyAI Pro (30 дней)",    "description": "30 запросов ИИ, 15 фото в день и 8 уведомлений на 30 дней", "stars": 120, "days": 30},
    "max":    {"name": "Max",    "title": "StudyAI Max (30 дней)",    "description": "Безлимит на ИИ, фото и уведомления на 30 дней", "stars": 250, "days": 30},
}

MENU_BUTTONS = {
    "📂 Меню", "🔙 Назад в главное меню", "👤 Профиль",
    "⭐ Подписка", "❓ Помощь", "🤖 Задать вопрос", "📝 Сократить текст",
    "📷 Разобрать фото", "🔄 Новый диалог", "🔔 Мои уведомления",
    "🔕 Мои уведомления", "➕ Добавить уведомление", "🎁 Пригласить друга",
    "❌ Отмена"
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

DAY_NAMES_SHORT = {
    "1": "Пн", "2": "Вт", "3": "Ср", "4": "Чт",
    "5": "Пт", "6": "Сб", "7": "Вс",
}

def _format_tz(offset: int) -> str:
    return f"UTC+{offset}" if offset >= 0 else f"UTC{offset}"

def _format_limit(value: int) -> str:
    return "∞" if value >= 999999 else str(value)

def _format_days_human(days: str) -> str:
    if not days:
        return "—"
    if days.strip().lower() == "everyday":
        return "Каждый день"
    parts = [DAY_NAMES_SHORT.get(d.strip(), d.strip()) for d in days.split(",") if d.strip()]
    return ", ".join(parts) if parts else days

def _render_notification_card(notif: dict) -> tuple[str, InlineKeyboardMarkup]:
    is_active = notif.get("is_active", True)
    status_label = "🟢 Включено" if is_active else "⏸ На паузе"
    toggle_label = "⏸ Выкл" if is_active else "▶️ Вкл"

    text = (
        f"🆔 ID: <code>{notif['id']}</code> • <b>{status_label}</b>\n"
        f"⏰ Время: <code>{html.escape(notif['time'])}</code>\n"
        f"📅 Дни: <code>{html.escape(_format_days_human(notif['days']))}</code>\n"
        f"💬 Текст: {html.escape(notif['message_text'])}"
    )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=toggle_label, callback_data=f"toggle_notif_{notif['id']}"),
            InlineKeyboardButton(text="🗑 Удалить", callback_data=f"del_notif_{notif['id']}"),
        ],
        [
            InlineKeyboardButton(text="⏰ Время", callback_data=f"edit_notif_time_{notif['id']}"),
            InlineKeyboardButton(text="✏️ Текст", callback_data=f"edit_notif_text_{notif['id']}"),
        ],
    ])
    return text, keyboard

def _build_days_picker_keyboard(selected_days: list[str]) -> InlineKeyboardMarkup:
    selected_set = set(selected_days)

    def _day_btn(day_num: str) -> InlineKeyboardButton:
        prefix = "✅ " if day_num in selected_set else ""
        return InlineKeyboardButton(text=f"{prefix}{DAY_NAMES_SHORT[day_num]}", callback_data=f"pick_day_{day_num}")

    return InlineKeyboardMarkup(inline_keyboard=[
        [_day_btn("1"), _day_btn("2"), _day_btn("3"), _day_btn("4")],
        [_day_btn("5"), _day_btn("6"), _day_btn("7")],
        [InlineKeyboardButton(text="📅 Каждый день", callback_data="pick_day_everyday")],
        [InlineKeyboardButton(text="✅ Готово", callback_data="pick_day_done")],
    ])

def _build_tz_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="UTC+2", callback_data="set_tz_2"),
            InlineKeyboardButton(text="UTC+3 (МСК)", callback_data="set_tz_3"),
            InlineKeyboardButton(text="UTC+4", callback_data="set_tz_4"),
        ],
        [
            InlineKeyboardButton(text="UTC+5", callback_data="set_tz_5"),
            InlineKeyboardButton(text="UTC+6", callback_data="set_tz_6"),
            InlineKeyboardButton(text="UTC+7", callback_data="set_tz_7"),
        ],
        [
            InlineKeyboardButton(text="UTC+8", callback_data="set_tz_8"),
            InlineKeyboardButton(text="✏️ Другой", callback_data="set_tz_custom"),
        ],
    ])

@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext, command: CommandObject):
    await state.clear()
    invited_by = None
    if command.args and command.args.startswith("ref_"):
        ref_part = command.args[4:]
        if ref_part.isdigit():
            invited_by = int(ref_part)

    is_new = add_user(message.from_user.id, message.from_user.username, invited_by=invited_by)
    safe_name = html.escape(message.from_user.first_name or "друг")
    welcome_text = (
        f"Привет, <b>{safe_name}</b>! Я StudyAI — твой умный помощник для учебы.\n"
        "Выбери нужный раздел в меню 👇"
    )

    if is_new and invited_by and invited_by != message.from_user.id:
        welcome_text += "\n\n🎁 Ты перешёл по приглашению друга — тебе начислено <b>+2 бонусных запроса ИИ</b>!"
        try:
            await message.bot.send_message(
                chat_id=invited_by,
                text="🎉 По твоей ссылке присоединился друг! Тебе начислено <b>+3 бонусных запроса ИИ</b>.",
                parse_mode="HTML",
            )
        except Exception:
            pass

    await message.answer(welcome_text, reply_markup=main_keyboard, parse_mode="HTML")

@router.message(Command("help"))
@router.message(F.text == "❓ Помощь")
async def cmd_help(message: Message, state: FSMContext):
    await state.clear()
    _ensure_user(message)
    help_text = (
        "❓ <b>Как пользоваться StudyAI:</b>\n\n"
        "• <b>🤖 Задать вопрос</b> (или просто напиши текст) — бот отвечает на вопросы и <b>помнит контекст</b> последних сообщений.\n"
        "• <b>🔄 Новый диалог</b> (<code>/new</code>) — очищает память диалога, чтобы начать новую тему с чистого листа.\n"
        "• <b>📝 Сократить текст</b> — делает краткий конспект из длинной лекции или параграфа.\n"
        "• <b>📷 Разобрать фото</b> — отправь фото задачи (можно с подписью-вопросом), и бот разберёт её по шагам.\n"
        "• <b>🔔 Уведомления</b> — создавай напоминания об учёбе. В «👤 Профиль» можно настроить свой часовой пояс.\n"
        "• <b>🎁 Пригласить друга</b> — получай <b>+3 бонусных запроса ИИ</b> за каждого друга!"
    )
    await message.answer(help_text, reply_markup=main_keyboard, parse_mode="HTML")

@router.message(Command("cancel"))
@router.message(F.text == "❌ Отмена")
async def cmd_cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Действие отменено.", reply_markup=main_keyboard)

@router.message(Command("new"))
@router.message(F.text == "🔄 Новый диалог")
async def cmd_new_dialog(message: Message, state: FSMContext):
    await state.clear()
    _ensure_user(message)
    clear_chat_history(message.from_user.id)
    await message.answer("🧹 Память диалога очищена! Можешь задать новый вопрос.", reply_markup=menu_keyboard)

@router.message(Command("setsub"))
async def change_subscription(message: Message):
    if message.from_user.id != ADMIN_ID:
        await message.answer("❌ У тебя нет прав на выполнение этой команды.")
        return

    valid_subs = {"free", "medium", "pro", "max"}
    args = (message.text or "").split()
    days: int | None = None

    if len(args) == 2 and args[1].lower() in valid_subs:
        target_id = message.from_user.id
        new_sub = args[1].lower()
    elif len(args) >= 3 and args[2].lower() in valid_subs:
        try:
            target_id = int(args[1])
        except ValueError:
            await message.answer("❌ ID пользователя должен быть числом. Пример: <code>/setsub 123456789 pro 30</code>", parse_mode="HTML")
            return
        new_sub = args[2].lower()
        if len(args) >= 4:
            try:
                days = int(args[3])
                if days <= 0:
                    raise ValueError
            except ValueError:
                await message.answer("❌ Количество дней должно быть положительным числом.", parse_mode="HTML")
                return
    else:
        await message.answer(
            "Использование:\n"
            "• <code>/setsub pro</code> — сменить тариф себе\n"
            "• <code>/setsub 123456789 pro</code> — выдать бессрочно\n"
            "• <code>/setsub 123456789 pro 30</code> — выдать на 30 дней\n\n"
            "Доступные тарифы: <code>free</code>, <code>medium</code>, <code>pro</code>, <code>max</code>",
            parse_mode="HTML"
        )
        return

    updated = set_user_subscription(target_id, new_sub, days=days)
    if not updated:
        await message.answer(f"⚠️ Пользователь с ID <code>{target_id}</code> не найден в базе (он ещё не запускал бота).", parse_mode="HTML")
        return

    duration_note = f" на <b>{days} дн.</b>" if days else ""
    if target_id == message.from_user.id:
        await message.answer(f"✅ Твой тариф успешно изменен на: <b>{new_sub.upper()}</b>{duration_note}", parse_mode="HTML")
    else:
        await message.answer(f"✅ Тариф пользователя <code>{target_id}</code> изменен на: <b>{new_sub.upper()}</b>{duration_note}", parse_mode="HTML")

@router.message(Command("stats"))
async def cmd_stats(message: Message):
    if message.from_user.id != ADMIN_ID:
        await message.answer("❌ У тебя нет прав на выполнение этой команды.")
        return

    stats = get_bot_stats()
    stats_text = (
        "📊 <b>Статистика StudyAI:</b>\n\n"
        f"👥 Всего пользователей: <b>{stats['total_users']}</b>\n"
        f"⭐ С платной подпиской: <b>{stats['paid_users']}</b>\n"
        f"🔥 Активных сегодня: <b>{stats['active_today']}</b>\n"
        f"🤖 Запросов ИИ сегодня: <b>{stats['ai_today']}</b>\n"
        f"📷 Фото разобрано сегодня: <b>{stats['photos_today']}</b>\n"
        f"🔔 Активных уведомлений: <b>{stats['total_notifications']}</b>\n"
        f"🌟 Всего получено Stars: <b>{stats['total_stars']}</b>"
    )
    await message.answer(stats_text, parse_mode="HTML")

@router.message(Command("broadcast"))
async def cmd_broadcast(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        await message.answer("❌ У тебя нет прав на выполнение этой команды.")
        return

    await state.set_state(AdminStates.waiting_for_broadcast)
    await message.answer(
        "📢 Отправь сообщение (текст или фото с подписью), которое нужно разослать всем пользователям бота.\n"
        "Для отмены нажми «❌ Отмена».",
        reply_markup=cancel_keyboard,
    )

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
    details = get_user_details(user.id)

    sub = details["subscription"] if details else "free"
    plan_limits = LIMITS.get(sub, LIMITS["free"])
    ai_c = details["ai_count"] if details else 0
    photo_c = details["photo_count"] if details else 0
    bonus_ai = details["bonus_ai"] if details else 0
    sub_expires = details["sub_expires"] if details else None
    tz_offset = details["timezone_offset"] if details else 3
    referrals_count = details["referrals_count"] if details else 0
    safe_name = html.escape(user.first_name or "Ученик")

    exp_line = f"\n⏳ Действует до: <code>{sub_expires}</code>" if sub_expires else ""
    profile_text = (
        f"👤 <b>Твой профиль:</b>\n\n"
        f"🆔 ID: <code>{user.id}</code>\n"
        f"📛 Имя: <b>{safe_name}</b>\n"
        f"⭐ Тариф: <b>{sub.upper()}</b>{exp_line}\n"
        f"🤖 Запросов ИИ сегодня: <b>{ai_c} / {_format_limit(plan_limits['ai'])}</b>\n"
        f"🎁 Бонусных запросов ИИ: <b>{bonus_ai}</b>\n"
        f"📷 Фото сегодня: <b>{photo_c} / {_format_limit(plan_limits['photo'])}</b>\n"
        f"🔔 Уведомлений: <b>{len(notifications)} / {_format_limit(plan_limits['notif'])}</b>\n"
        f"🌍 Часовой пояс: <b>{_format_tz(tz_offset)}</b>\n"
        f"👥 Приглашено друзей: <b>{referrals_count}</b>"
    )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🌍 Изменить часовой пояс", callback_data="choose_tz")]
    ])
    await message.answer(profile_text, parse_mode="HTML", reply_markup=keyboard)

@router.message(F.text == "🎁 Пригласить друга")
async def show_referral(message: Message, state: FSMContext):
    await state.clear()
    _ensure_user(message)
    details = get_user_details(message.from_user.id)
    me = await message.bot.get_me()
    ref_link = f"https://t.me/{me.username}?start=ref_{message.from_user.id}"

    ref_text = (
        "🎁 <b>Приглашай друзей и получай запросы ИИ!</b>\n\n"
        "• За каждого нового друга ты получаешь <b>+3 бонусных запроса ИИ</b>.\n"
        "• Твой друг сразу получает <b>+2 бонусных запроса</b>.\n\n"
        f"👥 Приглашено друзей: <b>{details['referrals_count']}</b>\n"
        f"🤖 Твои бонусные запросы: <b>{details['bonus_ai']}</b>\n\n"
        f"🔗 <b>Твоя ссылка:</b>\n<code>{ref_link}</code>"
    )
    await message.answer(ref_text, parse_mode="HTML", reply_markup=menu_keyboard)

@router.message(F.text == "⭐ Подписка")
async def show_subscription(message: Message, state: FSMContext):
    await state.clear()
    _ensure_user(message)
    details = get_user_details(message.from_user.id)
    sub = details["subscription"] if details else "free"
    sub_expires = details["sub_expires"] if details else None

    exp_text = f" (до <code>{sub_expires}</code>)" if sub_expires else ""
    tariffs_info = (
        "⭐ <b>Управление подпиской и лимиты:</b>\n\n"
        f"Твой текущий тариф: <b>{sub.upper()}</b>{exp_text}\n\n"
        "<b>📋 Доступные тарифы (на 30 дней):</b>\n"
        f"• <b>Free:</b> 3 ИИ, 3 фото, 1 уведомление — бесплатно\n"
        f"• <b>Medium:</b> 10 ИИ, 8 фото, 3 уведомления — <b>{SUB_PLANS['medium']['stars']} ⭐</b>\n"
        f"• <b>Pro:</b> 30 ИИ, 15 фото, 8 уведомлений — <b>{SUB_PLANS['pro']['stars']} ⭐</b>\n"
        f"• <b>Max:</b> Безлимит (все лимиты сняты 🚀) — <b>{SUB_PLANS['max']['stars']} ⭐</b>\n\n"
        "Выбери тариф ниже для мгновенной оплаты через Telegram Stars:"
    )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"⭐ Купить Medium — {SUB_PLANS['medium']['stars']} ⭐", callback_data="buy_sub_medium")],
        [InlineKeyboardButton(text=f"🚀 Купить Pro — {SUB_PLANS['pro']['stars']} ⭐", callback_data="buy_sub_pro")],
        [InlineKeyboardButton(text=f"👑 Купить Max — {SUB_PLANS['max']['stars']} ⭐", callback_data="buy_sub_max")],
    ])
    await message.answer(tariffs_info, parse_mode="HTML", reply_markup=keyboard)

@router.callback_query(F.data.startswith("buy_sub_"))
async def process_buy_subscription(callback: CallbackQuery):
    plan_key = callback.data.removeprefix("buy_sub_")
    plan = SUB_PLANS.get(plan_key)
    if not plan:
        await callback.answer("⚠️ Тариф не найден.", show_alert=True)
        return

    await callback.message.answer_invoice(
        title=plan["title"],
        description=plan["description"],
        payload=f"sub:{plan_key}:{callback.from_user.id}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=plan["title"], amount=plan["stars"])],
    )
    await callback.answer()

@router.pre_checkout_query()
async def process_pre_checkout(pre_checkout_query: PreCheckoutQuery):
    parts = pre_checkout_query.invoice_payload.split(":")
    if len(parts) == 3 and parts[0] == "sub" and parts[1] in SUB_PLANS:
        await pre_checkout_query.answer(ok=True)
    else:
        await pre_checkout_query.answer(ok=False, error_message="Неверные данные платежа. Попробуй снова.")

@router.message(F.successful_payment)
async def process_successful_payment(message: Message):
    _ensure_user(message)
    payment = message.successful_payment
    parts = payment.invoice_payload.split(":")
    if len(parts) != 3 or parts[0] != "sub" or parts[1] not in SUB_PLANS:
        await message.answer("✅ Оплата получена! Если тариф не обновился автоматически, напиши администратору.")
        return

    plan_key = parts[1]
    plan = SUB_PLANS[plan_key]
    set_user_subscription(message.from_user.id, plan_key, days=plan["days"])
    record_payment(
        user_id=message.from_user.id,
        plan=plan_key,
        stars_amount=payment.total_amount,
        charge_id=payment.telegram_payment_charge_id,
    )
    details = get_user_details(message.from_user.id)
    expires = details["sub_expires"] if details else ""
    await message.answer(
        f"🎉 <b>Оплата прошла успешно!</b>\n\n"
        f"Твой тариф <b>{plan['name'].upper()}</b> активирован до <code>{expires}</code>.\n"
        "Приятной учёбы с StudyAI!",
        parse_mode="HTML",
        reply_markup=main_keyboard,
    )

@router.callback_query(F.data == "choose_tz")
async def callback_choose_tz(callback: CallbackQuery):
    await callback.message.answer(
        "🌍 Выбери свой часовой пояс (для точной отправки уведомлений):",
        reply_markup=_build_tz_keyboard(),
    )
    await callback.answer()

@router.callback_query(F.data == "set_tz_custom")
async def callback_custom_tz(callback: CallbackQuery, state: FSMContext):
    await state.set_state(NotificationStates.waiting_for_timezone)
    await callback.message.answer(
        "✏️ Введи смещение от UTC в часах (целое число от <code>-12</code> до <code>14</code>, например <code>3</code> или <code>4</code>):",
        parse_mode="HTML",
        reply_markup=cancel_keyboard,
    )
    await callback.answer()

@router.callback_query(F.data.startswith("set_tz_"))
async def callback_set_tz(callback: CallbackQuery):
    raw_offset = callback.data.removeprefix("set_tz_")
    try:
        offset = int(raw_offset)
    except ValueError:
        await callback.answer("⚠️ Неверный часовой пояс.", show_alert=True)
        return

    add_user(callback.from_user.id, callback.from_user.username)
    set_user_timezone(callback.from_user.id, offset)
    await callback.message.edit_text(
        f"✅ Часовой пояс обновлён: <b>{_format_tz(offset)}</b>",
        parse_mode="HTML",
    )
    await callback.answer()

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
    details = get_user_details(message.from_user.id)
    tz_offset = details["timezone_offset"] if details else 3
    notifications = get_user_notifications(message.from_user.id)

    tz_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🌍 Изменить часовой пояс", callback_data="choose_tz")]
    ])

    if not notifications:
        await message.answer(
            f"У тебя пока нет настроенных уведомлений.\n"
            f"🌍 Часовой пояс: <b>{_format_tz(tz_offset)}</b>\n\n"
            "Нажми <b>«➕ Добавить уведомление»</b>, чтобы создать первое напоминание!",
            parse_mode="HTML",
            reply_markup=tz_keyboard,
        )
        return

    await message.answer(
        f"📋 <b>Твои уведомления</b> (часовой пояс: <b>{_format_tz(tz_offset)}</b>):",
        parse_mode="HTML",
        reply_markup=tz_keyboard,
    )
    for notif in notifications:
        text, keyboard = _render_notification_card(notif)
        await message.answer(text, parse_mode="HTML", reply_markup=keyboard)

@router.callback_query(F.data.startswith("toggle_notif_"))
async def process_toggle_notification(callback: CallbackQuery):
    notif_id = int(callback.data.removeprefix("toggle_notif_"))
    user_id = callback.from_user.id
    new_state = toggle_notification(notif_id, user_id)
    if new_state is None:
        await callback.answer("⚠️ Не удалось найти это уведомление.", show_alert=True)
        return

    notif = get_notification_by_id(notif_id, user_id)
    if notif:
        text, keyboard = _render_notification_card(notif)
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    await callback.answer("▶️ Уведомление включено" if new_state else "⏸ Уведомление поставлено на паузу")

@router.callback_query(F.data.startswith("edit_notif_time_"))
async def process_edit_notif_time_start(callback: CallbackQuery, state: FSMContext):
    notif_id = int(callback.data.removeprefix("edit_notif_time_"))
    notif = get_notification_by_id(notif_id, callback.from_user.id)
    if not notif:
        await callback.answer("⚠️ Не удалось найти это уведомление.", show_alert=True)
        return

    await state.set_state(NotificationStates.waiting_for_edit_time)
    await state.update_data(edit_notif_id=notif_id)
    await callback.message.answer(
        f"⏰ Введи новое время для уведомления #{notif_id} в формате ЧЧ:ММ (например, <code>09:30</code>):",
        parse_mode="HTML",
        reply_markup=cancel_keyboard,
    )
    await callback.answer()

@router.callback_query(F.data.startswith("edit_notif_text_"))
async def process_edit_notif_text_start(callback: CallbackQuery, state: FSMContext):
    notif_id = int(callback.data.removeprefix("edit_notif_text_"))
    notif = get_notification_by_id(notif_id, callback.from_user.id)
    if not notif:
        await callback.answer("⚠️ Не удалось найти это уведомление.", show_alert=True)
        return

    await state.set_state(NotificationStates.waiting_for_edit_text)
    await state.update_data(edit_notif_id=notif_id)
    await callback.message.answer(
        f"✏️ Введи новый текст для уведомления #{notif_id}:",
        reply_markup=cancel_keyboard,
    )
    await callback.answer()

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

async def _finalize_notification_creation(user_id: int, state: FSMContext, parsed_days: str) -> tuple[bool, str]:
    user_data = await state.get_data()
    time_val = user_data.get("time")
    msg_text = user_data.get("message_text")
    if not time_val or not msg_text:
        await state.clear()
        return False, "⚠️ Данные создания уведомления устарели. Пожалуйста, начни заново через «➕ Добавить уведомление»."

    allowed, err_msg = check_and_use_limit(user_id, 'notif')
    if not allowed:
        await state.clear()
        return False, err_msg

    add_notification(
        user_id=user_id,
        time=time_val,
        days=parsed_days,
        message_text=msg_text,
    )
    await state.clear()
    return True, (
        f"✅ Уведомление создано и зашифровано!\n\n"
        f"⏰ Время: <code>{html.escape(time_val)}</code>\n"
        f"📅 Дни: <code>{html.escape(_format_days_human(parsed_days))}</code>\n"
        f"💬 Текст: {html.escape(msg_text)}"
    )

@router.callback_query(NotificationStates.waiting_for_days, F.data.startswith("pick_day_"))
async def process_pick_day_callback(callback: CallbackQuery, state: FSMContext):
    action = callback.data.removeprefix("pick_day_")
    user_id = callback.from_user.id

    if action == "everyday":
        ok, result_text = await _finalize_notification_creation(user_id, state, "everyday")
        await callback.message.edit_text(result_text, parse_mode="HTML")
        await callback.message.answer("Что делаем дальше?", reply_markup=menu_keyboard)
        await callback.answer()
        return

    if action == "done":
        data = await state.get_data()
        selected_days = sorted(data.get("selected_days", []), key=int)
        if not selected_days:
            await callback.answer("⚠️ Сначала выбери хотя бы один день или нажми «Каждый день».", show_alert=True)
            return
        ok, result_text = await _finalize_notification_creation(user_id, state, ",".join(selected_days))
        await callback.message.edit_text(result_text, parse_mode="HTML")
        await callback.message.answer("Что делаем дальше?", reply_markup=menu_keyboard)
        await callback.answer()
        return

    if action in DAY_NAMES_SHORT:
        data = await state.get_data()
        selected_days = list(data.get("selected_days", []))
        if action in selected_days:
            selected_days.remove(action)
        else:
            selected_days.append(action)
        selected_days.sort(key=int)
        await state.update_data(selected_days=selected_days)
        await callback.message.edit_reply_markup(reply_markup=_build_days_picker_keyboard(selected_days))
        await callback.answer()
        return

    await callback.answer()

@router.message(F.text == "➕ Добавить уведомление")
async def start_notification_creation(message: Message, state: FSMContext):
    await state.clear()
    _ensure_user(message)
    allowed, err_msg = check_and_use_limit(message.from_user.id, 'notif')
    if not allowed:
        await message.answer(err_msg, parse_mode="HTML", reply_markup=menu_keyboard)
        return

    details = get_user_details(message.from_user.id)
    tz_offset = details["timezone_offset"] if details else 3
    await message.answer(
        f"Введи текст для уведомления, которое хочешь получать (твой часовой пояс: <b>{_format_tz(tz_offset)}</b>):",
        parse_mode="HTML",
        reply_markup=cancel_keyboard,
    )
    await state.set_state(NotificationStates.waiting_for_text)

@router.message(AdminStates.waiting_for_broadcast)
async def process_broadcast(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        await state.clear()
        return

    await state.clear()
    user_ids = get_all_user_ids()
    sent = 0
    failed = 0
    await message.answer(f"⏳ Начинаю рассылку для {len(user_ids)} пользователей...", reply_markup=main_keyboard)

    for uid in user_ids:
        if uid == ADMIN_ID:
            continue
        try:
            await message.copy_to(chat_id=uid)
            sent += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.05)

    await message.answer(f"📢 <b>Рассылка завершена!</b>\n✅ Доставлено: <b>{sent}</b>\n⚠️ Ошибок: <b>{failed}</b>", parse_mode="HTML")

@router.message(NotificationStates.waiting_for_timezone)
async def process_custom_timezone(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("⚠️ Введи целое число от -12 до 14 (например, 3 или 4):")
        return
    try:
        offset = int(message.text.strip().lstrip("+"))
    except ValueError:
        await message.answer("⚠️ Нужно ввести целое число от <code>-12</code> до <code>14</code>.", parse_mode="HTML")
        return
    if not (-12 <= offset <= 14):
        await message.answer("⚠️ Смещение должно быть от <code>-12</code> до <code>14</code>.", parse_mode="HTML")
        return

    _ensure_user(message)
    set_user_timezone(message.from_user.id, offset)
    await state.clear()
    await message.answer(f"✅ Часовой пояс сохранён: <b>{_format_tz(offset)}</b>", parse_mode="HTML", reply_markup=main_keyboard)

@router.message(NotificationStates.waiting_for_edit_time)
async def process_edit_notification_time(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("⚠️ Введи время текстом в формате ЧЧ:ММ (например, <code>09:30</code>):", parse_mode="HTML")
        return
    parsed_time = _parse_notification_time(message.text)
    if not parsed_time:
        await message.answer("⚠️ Неверный формат времени. Напиши в формате ЧЧ:ММ, например <code>08:30</code>.", parse_mode="HTML")
        return

    data = await state.get_data()
    notif_id = data.get("edit_notif_id")
    await state.clear()
    if not notif_id or not update_notification_time(notif_id, message.from_user.id, parsed_time):
        await message.answer("⚠️ Не удалось обновить уведомление.", reply_markup=menu_keyboard)
        return

    await message.answer(
        f"✅ Время уведомления #{notif_id} изменено на <code>{parsed_time}</code>!",
        parse_mode="HTML",
        reply_markup=menu_keyboard,
    )

@router.message(NotificationStates.waiting_for_edit_text)
async def process_edit_notification_text(message: Message, state: FSMContext):
    if not message.text or not message.text.strip():
        await message.answer("⚠️ Пожалуйста, отправь новый текст напоминания.")
        return

    data = await state.get_data()
    notif_id = data.get("edit_notif_id")
    new_text = message.text.strip()
    await state.clear()
    if not notif_id or not update_notification_text(notif_id, message.from_user.id, new_text):
        await message.answer("⚠️ Не удалось обновить уведомление.", reply_markup=menu_keyboard)
        return

    await message.answer(
        f"✅ Текст уведомления #{notif_id} обновлён!",
        reply_markup=menu_keyboard,
    )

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
    await state.update_data(time=parsed_time, selected_days=[])
    await state.set_state(NotificationStates.waiting_for_days)
    await message.answer(
        "📅 Выбери дни недели кнопками ниже и нажми <b>«✅ Готово»</b>\n"
        "(или просто напиши их текстом, например <code>1,3,5</code> или <code>everyday</code>):",
        parse_mode="HTML",
        reply_markup=_build_days_picker_keyboard([]),
    )

@router.message(NotificationStates.waiting_for_days)
async def process_notification_days(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("⚠️ Выбери дни кнопками выше или укажи текстом, например <code>1,3,5</code> или <code>everyday</code>:", parse_mode="HTML")
        return
    parsed_days = _parse_notification_days(message.text)
    if not parsed_days:
        await message.answer("⚠️ Не понял дни недели. Нажми кнопки выше или введи цифры от 1 до 7 (например <code>1,3,5</code>) или <code>everyday</code>:", parse_mode="HTML")
        return

    _, result_text = await _finalize_notification_creation(message.from_user.id, state, parsed_days)
    await message.answer(result_text, parse_mode="HTML", reply_markup=menu_keyboard)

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
    await message.answer("⚠️ Ты нажал «Разобрать фото», но прислал текст. Пожалуйста, отправь изображение с заданием или нажми «❌ Отмена».")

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
        if response.text:
            add_chat_message(message.from_user.id, "user", f"[Фото с заданием] {prompt}")
            add_chat_message(message.from_user.id, "model", response.text)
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
        history = get_chat_history(message.from_user.id, limit=8)
        contents = [
            types.Content(role=item["role"], parts=[types.Part.from_text(text=item["content"])])
            for item in history
        ]
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=message.text)]))

        response = await get_ai_client().aio.models.generate_content(
            model=MODEL_NAME,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_QA,
                temperature=0.7,
            ),
        )
        if response.text:
            add_chat_message(message.from_user.id, "user", message.text)
            add_chat_message(message.from_user.id, "model", response.text)
        await _send_ai_response(message, response.text)
    except Exception as e:
        await message.answer(f"⚠️ Произошла ошибка при обращении к ИИ: {e}")