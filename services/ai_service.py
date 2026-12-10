import os
from google import genai
from google.genai import types

# Инициализируем асинхронный клиент с твоим ключом AI_API_KEY
client = genai.Client(api_key=os.getenv("AI_API_KEY"))

# Системная инструкция, чтобы бот отвечал как умный учебный помощник
SYSTEM_INSTRUCTION = (
    "Ты — StudyAI, дружелюбный и точный учебный помощник для школьников и студентов. "
    "Объясняй сложные темы простым языком, структурируй ответы с помощью списков, "
    "не лей воду и помогай разобраться в сути предмета."
)

async def ask_gemini_text(user_text: str) -> str:
    """Отправляет текстовый вопрос в Gemini и возвращает ответ."""
    try:
        response = await client.aio.models.generate_content(
            model="gemini-2.5-flash",
            contents=user_text,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                temperature=0.7,
            ),
        )
        return response.text
    except Exception as e:
        return f"Произошла ошибка при обращении к ИИ: {e}"