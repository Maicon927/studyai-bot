import io
import os
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.enums import ChatAction

from google import genai
from google.genai import types

from telegram.keyboards import main_keyboard, menu_keyboard
from telegram.states import NotificationStates, AIStates

from database.db import (
    add_user, add_notification, get_user_notifications, 
    check_and_use_limit, get_user_info, set_user_subscription,
    delete_notification
)

router = Router()

# Твой уникальный администраторский ID
ADMIN_ID = 8934915533

client = genai.Client(api_key=os.getenv("AI_API_KEY"))
MODEL_NAME = "gemini-3.5-flash-lite"

SYSTEM_QA = (
    "Ты — StudyAI, точный учебный помощник для школьников и студентов. "
    "НИКОГДА не здоровайся (не пиши 'Привет', 'Здравствуй' и т.д.) и не используй вступительные фразы. "
    "Сразу переходи к сути вопроса, объясняй сложные темы простым языком. "
    "Используй теги <b>жирный текст</b> для выделения главного и <code>код</code> для формул."
)

SYSTEM_SUMMARIZE = (
    "Ты — эксперт по составлению учебных конспектов. "
    "НИКОГДА не здоровайся и не пиши вступлений. Сразу выдавай четкую выжимку по структуре, используя HTML-теги:\n"
    "1. <b>Суть в 2 предложениях:</b> ...\n"
    "2. <b>Главные тезисы:</b> (3–5 пунктов через •)\n"
    "3. <b>Ключевые даты и термины:</b> ..."
)

SYSTEM_PHOTO_SOLVER = (
    "Ты — StudyAI, точный учебный помощник и репетитор для школьников и студентов. "
    "НИКОГДА не здоровайся и не пиши вступительных фраз. "
    "Пользователь прислал фото с заданием. Внимательно изучи его, объясни суть простым языком "
    "и помоги решить задачу шаг за шаг. Используй <b>теги</b> для выделения ключевых шагов ответа."
)

MENU_BUTTONS = {
    "📂 Меню", "🔙 Назад в главное меню", "👤 Профиль",
    "⭐ Подписка", "🤖 Задать вопрос", "📝 Сократить текст",
    "📷 Разобрать фото", "🔕 Мои уведомления", "➕ Добавить уведомление"
}

@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    add_user(message.from_user.id, message.from_user.username)
    await message.answer(
        f"Привет, <b>{message.from_user.first_name}</b>! Я StudyAI — твой умный помощник для учебы.\n"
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

    args = message.text.split()
    if len(args) < 2 or args[1].lower() not in ['free', 'medium', 'pro', 'max']:
        await message.answer("Использование: <code>/setsub free</code>, <code>/setsub medium</code>, <code>/setsub pro</code> или <code>/setsub max</code>", parse_mode="HTML")
        return
    
    new_sub = args[1].lower()
    set_user_subscription(message.from_user.id, new_sub)
    await message.answer(f"✅ Твой тариф успешно изменен на: <b>{new_sub.upper()}</b>", parse_mode="HTML")

@router.message(F.text == "📂 Меню")
async def open_menu(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("📁 <b>Главное меню функций:</b>\nВыбери, что хочешь сделать:", reply_markup=menu_keyboard, parse_mode="HTML")

@router.message(F.text == "🔙 Назад в главное меню")
async def back_to_main(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Ты вернулся в главное меню.", reply_markup=main_keyboard)

@router.message(F.text == "👤 Профиль")
async def show_profile(message: Message):
    user = message.from_user
    notifications = get_user_notifications(user.id)
    user_data = get_user_info(user.id)
    
    sub = user_data[0].upper() if user_data else "FREE"
    ai_c = user_data[1] if user_data else 0
    photo_c = user_data[2] if user_data else 0
    notif_c = user_data[3] if user_data else len(notifications)

    profile_text = (
        f"👤 <b>Твой профиль:</b>\n\n"
        f"🆔 ID: <code>{user.id}</code>\n"
        f"📛 Имя: <b>{user.first_name}</b>\n"
        f"⭐ Тариф: <b>{sub}</b>\n"
        f"🤖 Запросов ИИ сегодня: <b>{ai_c}</b>\n"
        f"📷 Фото разобрано сегодня: <b>{photo_c}</b>\n"
        f"🔔 Активных уведомлений: <b>{len(notifications)}</b>"
    )
    await message.answer(profile_text, parse_mode="HTML")

@router.message(F.text == "⭐ Подписка")
async def show_subscription(message: Message):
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

@router.message(F.text == "🔕 Мои уведомления")
async def show_notifications(message: Message):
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
            f"⏰ Время: <code>{notif['time']}</code>\n"
            f"📅 Дни: <code>{notif['days']}</code>\n"
            f"💬 Текст: {notif['message_text']}"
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
    allowed, err_msg = check_and_use_limit(message.from_user.id, 'notif')
    if not allowed:
        await message.answer(err_msg, parse_mode="HTML", reply_markup=menu_keyboard)
        return

    await message.answer("Введи текст для уведомления, которое хочешь получать:")
    await state.set_state(NotificationStates.waiting_for_text)

@router.message(NotificationStates.waiting_for_text)
async def process_notification_text(message: Message, state: FSMContext):
    await state.update_data(message_text=message.text)
    await message.answer("Отлично! Теперь введи время отправки в формате ЧЧ:ММ (например, <code>18:00</code>):", parse_mode="HTML")
    await state.set_state(NotificationStates.waiting_for_time)

@router.message(NotificationStates.waiting_for_time)
async def process_notification_time(message: Message, state: FSMContext):
    await state.update_data(time=message.text.strip())
    await message.answer("В какие дни отправлять? Укажи через запятую (например: <code>1,3,5</code> или <code>everyday</code>):", parse_mode="HTML")
    await state.set_state(NotificationStates.waiting_for_days)

@router.message(NotificationStates.waiting_for_days)
async def process_notification_days(message: Message, state: FSMContext):
    user_data = await state.get_data()
    add_notification(
        user_id=message.from_user.id,
        time=user_data.get("time"),
        days=message.text.strip(),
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
    
    allowed, err_msg = check_and_use_limit(message.from_user.id, 'ai')
    if not allowed:
        await state.clear()
        await message.answer(err_msg, reply_markup=menu_keyboard, parse_mode="HTML")
        return

    await message.bot.send_chat_action(chat_id=message.chat.id, action=ChatAction.TYPING)
    try:
        response = await client.aio.models.generate_content(
            model=MODEL_NAME,
            contents=f"Сократи этот учебный материал:\n\n{message.text}",
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_SUMMARIZE,
                temperature=0.4,
            ),
        )
        await state.clear()
        await message.answer(response.text, reply_markup=menu_keyboard, parse_mode="HTML")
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

        response = await client.aio.models.generate_content(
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
        await message.answer(response.text, reply_markup=menu_keyboard, parse_mode="HTML")
    except Exception as e:
        await state.clear()
        await message.answer(f"⚠️ Не удалось разобрать фото: {e}", reply_markup=menu_keyboard)

@router.message(F.text)
async def handle_ai_question(message: Message, state: FSMContext):
    if message.text in MENU_BUTTONS:
        return
    
    allowed, err_msg = check_and_use_limit(message.from_user.id, 'ai')
    if not allowed:
        await state.clear()
        await message.answer(err_msg, parse_mode="HTML")
        return

    await state.clear()
    await message.bot.send_chat_action(chat_id=message.chat.id, action=ChatAction.TYPING)
    try:
        response = await client.aio.models.generate_content(
            model=MODEL_NAME,
            contents=message.text,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_QA,
                temperature=0.7,
            ),
        )
        await message.answer(response.text, parse_mode="HTML")
    except Exception as e:
        await message.answer(f"⚠️ Произошла ошибка при обращении к ИИ: {e}")