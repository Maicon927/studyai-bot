from aiogram.fsm.state import State, StatesGroup

class NotificationStates(StatesGroup):
    waiting_for_text = State()
    waiting_for_time = State()
    waiting_for_days = State()

class AIStates(StatesGroup):
    waiting_for_question = State()
    waiting_for_summarize = State()
    waiting_for_photo = State()  # <-- Новое состояние для фото