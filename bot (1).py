import asyncio
import json
import os
import sys
from aiohttp import web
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

# Тесттин жалпы убактысы (мүнөт менен)
TEST_DURATION_MINUTES = 30

if not BOT_TOKEN:
    print("Ката: BOT_TOKEN .env файлында табылган жок!")
    sys.exit(1)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

active_timers = {}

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
    viewing_feedback = State()

# Мугалим (Admin) жаңы JSON файл жөнөткөндө тестти жаңылоо
@dp.message(F.document)
async def handle_new_test_file(message: types.Message):
    if not ADMIN_ID or str(message.from_user.id) != str(ADMIN_ID):
        return

    if not message.document.file_name.endswith(".json"):
        await message.answer("⚠️ Сураныч, бир гана .json форматындагы файл жөнөтүңүз.")
        return

    file_id = message.document.file_id
    file = await bot.get_file(file_id)
    await bot.download_file(file.file_path, "questions.json")

    questions = load_questions()
    await message.answer(f"✅ Тест ийгиликтүү жаңыланды! Бардыгы {len(questions)} суроо жүктөлдү.")

@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    if user_id in active_timers:
        active_timers[user_id].cancel()
        del active_timers[user_id]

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
        f"Рахмат, {full_name}.\n"
        f"Тестке жалпы {TEST_DURATION_MINUTES} мүнөт убакыт берилет.\n"
        f"Баары даяр болсо, төмөнкү баскычты басыңыз:",
        reply_markup=keyboard
    )
    await state.set_state(TestState.ready_to_start)

async def test_timer(user_id: int, chat_id: int, state: FSMContext):
    try:
        total_seconds = TEST_DURATION_MINUTES * 60
        active_states = [TestState.answering, TestState.viewing_feedback]
        
        if total_seconds > 300:
            await asyncio.sleep(total_seconds - 300)
            if await state.get_state() in active_states:
                await bot.send_message(chat_id, "⚠️ Көңүл буруңуз! Тесттин бүтүшүнө 5 мүнөт калды!")
            
            await asyncio.sleep(180)
            if await state.get_state() in active_states:
                await bot.send_message(chat_id, "⏳ Шашылыңыз! Тесттин бүтүшүнө 2 мүнөт калды!")
            
            await asyncio.sleep(120)
        elif total_seconds > 120:
            await asyncio.sleep(total_seconds - 120)
            if await state.get_state() in active_states:
                await bot.send_message(chat_id, "⏳ Шашылыңыз! Тесттин бүтүшүнө 2 мүнөт калды!")
            await asyncio.sleep(120)
        else:
            await asyncio.sleep(total_seconds)

        if await state.get_state() in active_states:
            await finish_test_logic(user_id, chat_id, state, is_timeout=True)
    except asyncio.CancelledError:
        pass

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
        wrong_answers=[],
        last_question_msg_id=None
    )
    
    await message.answer(
        f"Тест башталды! Убакыт: {TEST_DURATION_MINUTES} мүнөт. Ийгилик!",
        reply_markup=types.ReplyKeyboardRemove()
    )
    
    user_id = message.from_user.id
    task = asyncio.create_task(test_timer(user_id, message.chat.id, state))
    active_timers[user_id] = task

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
        msg = await message_or_callback.message.edit_text(text, reply_markup=keyboard)
    else:
        msg = await message_or_callback.answer(text, reply_markup=keyboard)
        
    await state.update_data(last_question_msg_id=msg.message_id)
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
    
    user_answer_text = q_data["options"][selected_option]
    correct_answer_text = q_data["options"][correct_option]
    
    if selected_option == correct_option:
        score += 1
        feedback_status = "✅ Туура!"
    else:
        wrong_answers.append({
            "question_num": index + 1,
            "question": q_data["question"],
            "user_answer": user_answer_text,
            "correct_answer": correct_answer_text
        })
        feedback_status = f"❌ Туура эмес!\nТуура жооп: {correct_answer_text}"
        
    answered_count = index + 1
    next_index = index + 1
    await state.update_data(current_index=next_index, score=score, wrong_answers=wrong_answers)
    
    if next_index < len(questions):
        btn_text = "➡️ Кийинки суроого өтүү"
        prompt_text = "Кийинки суроого өтүңүз 👇"
    else:
        btn_text = "🏁 Тестти жыйынтыктоо"
        prompt_text = "Бардык суроолор бүттү. Жыйынтыкты көрүңүз 👇"
        
    next_keyboard = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=btn_text, callback_data="next_question")]]
    )
    
    feedback_text = (
        f"Суроо {answered_count} / {len(questions)}\n\n"
        f"{q_data['question']}\n\n"
        f"Сиздин жооп: {user_answer_text}\n"
        f"{feedback_status}\n\n"
        f"📊 Жалпы туура жооптор: {score} / {answered_count}\n"
        f"{prompt_text}"
    )
    
    await callback.message.edit_text(feedback_text, reply_markup=next_keyboard)
    await state.set_state(TestState.viewing_feedback)
    await callback.answer()

@dp.callback_query(TestState.viewing_feedback, F.data == "next_question")
async def go_to_next_question(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    questions = data["questions"]
    index = data["current_index"]
    
    if index < len(questions):
        await send_question(callback, state)
    else:
        await finish_test_logic(callback.from_user.id, callback.message.chat.id, state, callback=callback)
        
    await callback.answer()

async def finish_test_logic(user_id: int, chat_id: int, state: FSMContext, callback: types.CallbackQuery = None, is_timeout: bool = False):
    if user_id in active_timers:
        active_timers[user_id].cancel()
        del active_timers[user_id]

    data = await state.get_data()
    if not data:
        return

    full_name = data.get("full_name", "Белгисиз")
    score = data.get("score", 0)
    questions = data.get("questions", [])
    wrong_answers = data.get("wrong_answers", [])
    total = len(questions)
    
    header = "⏰ Убакыт бүттү! Тест автоматтык түрдө аяктады.\n\n" if is_timeout else "✅ Тест аяктады!\n\n"
    result_text = f"{header}Жыйынтык: {total} суроодон {score} туура таптыңыз."
    
    if callback:
        await callback.message.edit_text(result_text)
    else:
        last_msg_id = data.get("last_question_msg_id")
        if last_msg_id:
            try:
                await bot.edit_message_reply_markup(chat_id=chat_id, message_id=last_msg_id, reply_markup=None)
            except Exception:
                pass
        await bot.send_message(chat_id=chat_id, text=result_text)
    
    status_note = " (Убакыт бүтүп калды)" if is_timeout else ""
    admin_report = (
        f"Жаңы тест жыйынтыгы!{status_note}\n\n"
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
            for i in range(0, len(admin_report), 4000):
                await bot.send_message(chat_id=int(ADMIN_ID), text=admin_report[i:i+4000])
        except Exception as e:
            print(f"Мугалимге билдирүү жиберүүдө ката кетти: {e}")
            
    await state.clear()

# --- Render Web Service үчүн кошулган бөлүк ---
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
# ---------------------------------------------

async def main():
    await start_web_server()
    print("Бот жана веб-сервер ишке кирди...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
