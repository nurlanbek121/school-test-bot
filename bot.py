import os
import asyncio
from aiohttp import web
from aiogram import Bot, Dispatcher

import asyncio
import json
import os
import sys
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup
from dotenv import load_dotenv

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except AttributeError:
        pass

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = os.getenv("ADMIN_ID")

if not BOT_TOKEN:
    print("Ката: BOT_TOKEN .env файлында табылган жок!")
    sys.exit(1)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

def load_questions():
    try:
        with open("questions.json", "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return []

class TestState(StatesGroup):
    waiting_for_full_name = State()
    ready_to_start = State()
    answering = State()

@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Саламатсызбы! Тест тапшыруу үчүн сураныч, аты-жөнүңүздү жана классыңызды жазыңыз.\n"
        "(Мисалы: Асанов Үсөн, 9-А класс)"
    )
    await state.set_state(TestState.waiting_for_full_name)

@dp.message(TestState.waiting_for_full_name, F.text)
async def process_full_name(message: types.Message, state: FSMContext):
    full_name = message.text.strip()
    if len(full_name) < 3:
        await message.answer("Сураныч, толук аты-жөнүңүздү жана классыңызды туура жазыңыз.")
        return
    
    await state.update_data(full_name=full_name)
    
    keyboard = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="🚀 Тестти баштоо")]],
        resize_keyboard=True,
        one_time_keyboard=True
    )
    
    await message.answer(
        f"Рахмат, {full_name}.\nБаары даяр болсо, төмөнкү баскычты басыңыз:",
        reply_markup=keyboard
    )
    await state.set_state(TestState.ready_to_start)

@dp.message(TestState.ready_to_start, F.text == "🚀 Тестти баштоо")
async def start_test(message: types.Message, state: FSMContext):
    questions = load_questions()
    if not questions:
        await message.answer("Тилекке каршы, тесттик суроолор табылган жок.")
        await state.clear()
        return

    await state.update_data(
        questions=questions,
        current_index=0,
        score=0,
        wrong_answers=[]
    )
    
    await message.answer("Тест башталды! Ийгилик!", reply_markup=types.ReplyKeyboardRemove())
    await send_question(message, state)

async def send_question(message_or_callback, state: FSMContext):
    data = await state.get_data()
    questions = data["questions"]
    index = data["current_index"]
    
    q_data = questions[index]
    
    inline_keyboard = []
    for i, opt in enumerate(q_data["options"]):
        inline_keyboard.append([InlineKeyboardButton(text=opt, callback_data=f"answer_{i}")])
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=inline_keyboard)
    
    text = f"Суроо {index + 1} / {len(questions)}\n\n{q_data['question']}"
    
    if isinstance(message_or_callback, types.CallbackQuery):
        await message_or_callback.message.edit_text(text, reply_markup=keyboard)
    else:
        await message_or_callback.answer(text, reply_markup=keyboard)
    
    await state.set_state(TestState.answering)

@dp.callback_query(TestState.answering, F.data.startswith("answer_"))
async def process_answer(callback: types.CallbackQuery, state: FSMContext):
    selected_option = int(callback.data.split("_")[1])
    data = await state.get_data()
    
    questions = data["questions"]
    index = data["current_index"]
    score = data["score"]
    wrong_answers = data["wrong_answers"]
    
    q_data = questions[index]
    correct_option = q_data["correct_option"]
    
    if selected_option == correct_option:
        score += 1
    else:
        wrong_answers.append({
            "question_num": index + 1,
            "question": q_data["question"],
            "user_answer": q_data["options"][selected_option],
            "correct_answer": q_data["options"][correct_option]
        })
        
    index += 1
    await state.update_data(current_index=index, score=score, wrong_answers=wrong_answers)
    
    if index < len(questions):
        await send_question(callback, state)
    else:
        await finish_test(callback, state)
        
    await callback.answer()

async def finish_test(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    full_name = data["full_name"]
    score = data["score"]
    questions = data["questions"]
    wrong_answers = data["wrong_answers"]
    total = len(questions)
    
    result_text = (
        f"Тест аяктады!\n\n"
        f"Жыйынтык: {total} суроодон {score} туура таптыңыз."
    )
    await callback.message.edit_text(result_text)
    
    admin_report = (
        f"Жаңы тест жыйынтыгы!\n\n"
        f"Аты-жөнү, классы: {full_name}\n"
        f"Топтогон баллы: {score} / {total}\n"
    )
    
    if wrong_answers:
        admin_report += "\nКата кеткен суроолор:\n"
        for w in wrong_answers:
            admin_report += (
                f"- Суроо {w['question_num']}: {w['question']}\n"
                f"  • Окуучунун жообу: {w['user_answer']}\n"
                f"  • Туура жооп: {w['correct_answer']}\n"
            )
    else:
        admin_report += "\nБардык суроолорго туура жооп берди!"
        
    if ADMIN_ID:
        try:
            await bot.send_message(chat_id=int(ADMIN_ID), text=admin_report)
        except Exception as e:
            print(f"Мугалимге билдирүү жиберүүдө ката кетти: {e}")
            
    await state.clear()

async def main():
    print("Бот ишке кирди...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())

async def handle(request):
    return web.Response(text="Бот иштеп жатат!")

async def start_web_server():
    app = web.Application()
    app.router.add_get('/', handle)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()

async def main():
    # Веб-серверди жана ботту чогуу иштетүү
    await start_web_server()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
