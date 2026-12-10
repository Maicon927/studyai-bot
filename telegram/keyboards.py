from aiogram.types import ReplyKeyboardMarkup, KeyboardButton

# 1. Главная клавиатура (всегда внизу экрана)
main_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="📂 Меню"), KeyboardButton(text="👤 Профиль")],
        [KeyboardButton(text="⭐ Подписка")]
    ],
    resize_keyboard=True
)

# 2. Внутреннее меню со всеми функциями (открывается по кнопке "📂 Меню")
menu_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="🤖 Задать вопрос"), KeyboardButton(text="📝 Сократить текст")],
        [KeyboardButton(text="📷 Разобрать фото")],
        [KeyboardButton(text="🔔 Мои уведомления"), KeyboardButton(text="➕ Добавить уведомление")],
        [KeyboardButton(text="🔙 Назад в главное меню")]
    ],
    resize_keyboard=True
)