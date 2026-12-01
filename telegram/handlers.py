from aiogram import Router, F
from aiogram.types import Message
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

# Импортируем обе клавиатуры и состояния
from telegram.keyboards import main_keyboard, menu_keyboard
from telegram.states import NotificationStates

# Импортируем функции базы данных
from database.db import add_user, add_notification, get_user_notifications

router = Router()

@router.message(Command("start"))
async def cmd_start(message: Message):
    # Регистрируем пользователя в базе при старте
    add_user(message.from_user.id, message.from_user.username)
    
    await message.answer(
        f"Привет, {message.from_user.first_name}! Я StudyAI — твой умный помощник для учебы.\n"
        "Выбери нужный раздел на клавиатуре снизу 👇",
        reply_markup=main_keyboard
    )

# Кнопка: Открыть Меню со всеми функциями
@router.message(F.text == "📂 Меню")
async def open_menu(message: Message):
    await message.answer("📁 **Главное меню функций:**\nВыбери, что хочешь сделать:", reply_markup=menu_keyboard)

# Кнопка: Назад в главное меню
@router.message(F.text == "🔙 Назад в главное меню")
async def back_to_main(message: Message):
    await message.answer("Ты вернулся в главное меню.", reply_markup=main_keyboard)

# Кнопка: Профиль
@router.message(F.text == "👤 Профиль")
async def show_profile(message: Message):
    user = message.from_user
    notifications = get_user_notifications(user.id)
    
    profile_text = (
        f"👤 **Твой профиль:**\n\n"
        f"🆔 ID: `{user.id}`\n"
        f"📛 Имя: {user.first_name}\n"
        f"username: @{user.username if user.username else 'не указан'}\n"
        f"🔔 Активных уведомлений: {len(notifications)}"
    )
    await message.answer(profile_text, parse_mode="Markdown")

# Кнопка: Подписка
@router.message(F.text == "⭐ Подписка")
async def show_subscription(message: Message):
    await message.answer(
        "⭐ **Информация о подписке:**\n\n"
        "У тебя активна **Бесплатная версия** ($0 budget! 🚀).\n"
        "Все функции ИИ, шифрование данных и уведомления доступны тебе без ограничений."
    )

# Заглушка для будущих функций (Задать вопрос / Сократить текст)
@router.message(F.text == "🤖 Задать вопрос")
async def ai_question(message: Message):
    await message.answer("🤖 Функция вопросов к ИИ в разработке! Скоро здесь можно будет задавать любые вопросы по учебе.")

@router.message(F.text == "📝 Сократить текст")
async def ai_summarize(message: Message):
    await message.answer("📝 Функция сокращения текста в разработке! Скоро бот сможет делать краткие выжимки из лекций.")

# --- БЛОК УВЕДОМЛЕНИЙ ---

# Кнопка: Мои уведомления
@router.message(F.text == "🔕 Мои уведомления")
async def show_notifications(message: Message):
    user_id = message.from_user.id
    notifications = get_user_notifications(user_id)
    
    if not notifications:
        await message.answer("У тебя пока нет настроенных уведомлений.")
        return
    
    text = "📋 **Твои активные уведомления:**\n\n"
    for notif in notifications:
        text += (
            f"🆔 ID: `{notif['id']}`\n"
            f"⏰ Время: `{notif['time']}`\n"
            f"📅 Дни: `{notif['days']}`\n"
            f"💬 Текст: {notif['message_text']}\n"
            "-------------------\n"
        )
    
    await message.answer(text, parse_mode="Markdown")

# Кнопка: Добавить уведомление (Старт FSM)
@router.message(F.text == "➕ Добавить уведомление")
async def start_notification_creation(message: Message, state: FSMContext):
    await message.answer("Введи текст для уведомления, которое хочешь получать:")
    await state.set_state(NotificationStates.waiting_for_text)

# Шаг 1: Получаем текст и просим время
@router.message(NotificationStates.waiting_for_text)
async def process_notification_text(message: Message, state: FSMContext):
    await state.update_data(message_text=message.text)
    await message.answer("Отлично! Теперь введи время отправки в формате ЧЧ:ММ (например, `18:00`):")
    await state.set_state(NotificationStates.waiting_for_time)

# Шаг 2: Получаем время и просим дни (исправлена аннотация типа)
@router.message(NotificationStates.waiting_for_time)
async def process_notification_time(message: Message, state: FSMContext):
    time_text = message.text.strip()
    await state.update_data(time=time_text)
    await message.answer("В какие дни отправлять? Укажи через запятую (например: `1,3,5` — Пн, Ср, Пт или `everyday` для ежедневных):")
    await state.set_state(NotificationStates.waiting_for_days)

# Шаг 3: Получаем дни и сохраняем в базу (с шифрованием!)
@router.message(NotificationStates.waiting_for_days)
async def process_notification_days(message: Message, state: FSMContext):
    days_text = message.text.strip()
    user_data = await state.get_data()
    
    message_text = user_data.get("message_text")
    time = user_data.get("time")
    user_id = message.from_user.id
    
    # Сохраняем в базу (текст автоматически зашифруется внутри db.py)
    add_notification(user_id=user_id, time=time, days=days_text, message_text=message_text)
    
    # Очищаем состояние
    await state.clear()
    
    await message.answer(
        "✅ Уведомление успешно создано и надежно зашифровано в базе данных!",
        reply_markup=menu_keyboard
    )