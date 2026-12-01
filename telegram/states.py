from aiogram.fsm.state import State, StatesGroup

class NotificationStates(StatesGroup):
    waiting_for_text = State()   # Ждем текст уведомления
    waiting_for_time = State()   # Ждем время (например, 18:00)
    waiting_for_days = State()   # Ждем дни недели (например, 1,3,5)