import asyncio
import json
import os
import sys
import time
from typing import Any, Dict, Optional
from aiohttp import web
from aiogram import Bot, Dispatcher, F, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.base import BaseStorage, StateType, StorageKey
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

DEFAULT_DURATION_MINUTES = 30
SETTINGS_FILE = "settings.json"
FSM_STORAGE_FILE = "fsm_storage.json"

if not BOT_TOKEN:
    print("Ката: BOT_TOKEN .env файлында табылган жок!")
    sys.exit(1)

class FileStorage(BaseStorage):
    def __init__(self, filename: str = FSM_STORAGE_FILE):
        self.filename = filename
        self._lock = asyncio.Lock()
        self._storage: Dict[str, Dict[str, Any]] = self._load()

    def _load(self) -> Dict[str, Dict[str, Any]]:
        try:
            if os.path.exists(self.filename):
                with open(self.filename, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        return data
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def _save(self) -> None:
        tmp_file = f"{self.filename}.tmp"
        try:
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(self._storage, f, ensure_ascii=False)
            os.replace(tmp_file, self.filename)
        except OSError:
            pass

    @staticmethod
    def _make_key(key: StorageKey) -> str:
        return f"{key.bot_id}:{key.chat_id}:{key.user_id}:{key.destiny}"

    async def set_state(self, key: StorageKey, state: StateType = None) -> None:
        async with self._lock:
            k = self._make_key(key)
            entry = self._storage.setdefault(k, {"state": None, "data": {}})
            if isinstance(state, State):
                entry["state"] = state.state
            else:
                entry["state"] = state
            self._save()

    async def get_state(self, key: StorageKey) -> Optional[str]:
        async with self._lock:
            k = self._make_key(key)
            return self._storage.get(k, {}).get("state")

    async def set_data(self, key: StorageKey, data: Dict[str, Any]) -> None:
        async with self._lock:
            k = self._make_key(key)
            entry = self._storage.setdefault(k, {"state": None, "data": {}})
            entry["data"] = data
            self._save()

    async def get_data(self, key: StorageKey) -> Dict[str, Any]:
        async with self._lock:
            k = self._make_key(key)
            return dict(self._storage.get(k, {}).get("data", {}))

    async def close(self) -> None:
        pass

bot = Bot(token=BOT_TOKEN)
storage = FileStorage(FSM_STORAGE_FILE)
dp = Dispatcher(storage=storage)

active_timers = {}

def get_test_duration() -> int:
    try:
        if os.path.exists(SETTINGS_FILE):
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                duration = int(data.get("duration_minutes", DEFAULT_DURATION_MINUTES))
                if duration > 0:
                    return duration
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    return DEFAULT_DURATION_MINUTES

def set_test_duration(minutes: int):
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump({"duration_minutes": minutes}, f, ensure_ascii=False, indent=2)

def is_admin(user_id: int) -> bool:
    admin_id_clean = ADMIN_ID.strip() if ADMIN_ID else ""
    return bool(admin_id_clean and str(user_id) == admin_id_clean)

def load_questions():
    try:
        with open("questions.json", "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except (FileNotFoundError, json.JSONDecodeError):
        return []

def calculate_grade(score: int, total: int) -> tuple[float, int]:
    if total <= 0:
        return 0.0, 2
    percentage = (score / total) * 100
    if percentage >= 75:
        grade = 5
    elif percentage >= 50:
        grade = 4
    elif percentage >= 25:
        grade = 3
    else:
        grade = 2
    return round(percentage, 1), grade

class TestState(StatesGroup):
    waiting_for_full_name = State()
    ready_to_start = State()
    answering = State()
    viewing_feedback = State()

@dp.message(Command("time"))
async def cmd_set_time(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer(f"⛔ Сизде уруксат жок. Сиздин ID: {message.from_user.id}")
        return

    parts = (message.text or "").strip().split()
    current_duration = get_test_duration()

    if len(parts) < 2:
        await message.answer(
            f"⏱ Учурдагы тест убактысы: {current_duration} мүнөт.\n\n"
            f"Убакытты өзгөртүү үчүн минтип жазыңыз:\n"
            f"/time 45  (тестти 45 мүнөт кылуу үчүн)"
        )
        return

    try:
        new_minutes = int(parts[1])
        if new_minutes < 1 or new_minutes > 300:
            await message.answer("⚠️ Сураныч, 1ден 300гө чейинки мүнөт жазыңыз.")
            return

        set_test_duration(new_minutes)
        await message.answer(f"✅ Тесттин убактысы {new_minutes} мүнөт болуп өзгөртүлдү!")
    except ValueError:
        await message.answer("⚠️ Туура сан жазыңыз. Мисалы: /time 40")

@dp.message(F.document)
async def handle_new_test_file(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer(f"⛔ Сизде уруксат жок. Сиздин ID: {message.from_user.id}")
        return

    file_name = message.document.file_name or ""
    if not file_name.endswith(".json"):
        await message.answer("⚠️ Сураныч, бир гана .json форматындагы файл жөнөтүңүз.")
        return

    temp_path = "questions_upload.json"
    try:
        file = await bot.get_file(message.document.file_id)
        await bot.download_file(file.file_path, temp_path)

        with open(temp_path, "r", encoding="utf-8") as f:
            parsed = json.load(f)

        if not isinstance(parsed, list) or len(parsed) == 0:
            await message.answer("⚠️ JSON файлы бош же тизме (list) түрүндө эмес.")
            return

        for idx, q in enumerate(parsed, start=1):
            if not isinstance(q, dict) or "question" not in q or "options" not in q or "correct_option" not in q:
                await message.answer(f"❌ {idx}-суроодо 'question', 'options' же 'correct_option' талаасы жок!")
                return
            if not isinstance(q["options"], list) or len(q["options"]) < 2:
                await message.answer(f"❌ {idx}-суроонун варианттары (options) туура эмес!")
                return
            if not isinstance(q["correct_option"], int) or not (0 <= q["correct_option"] < len(q["options"])):
                await message.answer(f"❌ {idx}-суроонун туура жооп индекси (correct_option) ката жазылган!")
                return

        os.replace(temp_path, "questions.json")
        current_duration = get_test_duration()
        await message.answer(
            f"✅ Тест ийгиликтүү жаңыланды! Бардыгы {len(parsed)} суроо жүктөлдү.\n"
            f"⏱ Учурдагы убакыт: {current_duration} мүнөт (өзгөртүү үчүн: /time 45)."
        )
    except json.JSONDecodeError as e:
        await message.answer(f"❌ JSON форматында ката бар (сап {e.lineno}, мамыча {e.colno}): {e.msg}")
    except Exception as e:
        await message.answer(f"❌ Файлды жүктөөдө ката кетти: {e}")
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass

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

    duration = get_test_duration()
    await state.update_data(full_name=full_name, duration_minutes=duration)

    keyboard = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="🚀 Тестти баштоо")]],
        resize_keyboard=True,
        one_time_keyboard=True
    )

    await message.answer(
        f"Рахмат, {full_name}.\n"
        f"Тестке жалпы {duration} мүнөт убакыт берилет.\n"
        f"Баары даяр болсо, төмөнкү баскычты басыңыз:",
        reply_markup=keyboard
    )
    await state.set_state(TestState.ready_to_start)

async def test_timer(user_id: int, chat_id: int, state: FSMContext, duration_minutes: int):
    try:
        total_seconds = duration_minutes * 60
        active_states = [TestState.answering.state, TestState.viewing_feedback.state]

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

async def check_and_enforce_timeout(user_id: int, chat_id: int, state: FSMContext) -> bool:
    data = await state.get_data()
    end_time = data.get("end_time")
    if end_time and time.time() > end_time:
        await finish_test_logic(user_id, chat_id, state, is_timeout=True)
        return True
    return False

@dp.message(TestState.ready_to_start, F.text == "🚀 Тестти баштоо")
async def start_test(message: types.Message, state: FSMContext):
    questions = load_questions()
    if not questions:
        await message.answer("Тилекке каршы, тесттик суроолор табылган жок же JSON файлда синтаксистик ката бар.")
        await state.clear()
        return

    data = await state.get_data()
    duration = data.get("duration_minutes") or get_test_duration()
    end_time = time.time() + duration * 60

    await state.update_data(
        current_index=0,
        score=0,
        wrong_answers=[],
        last_question_msg_id=None,
        end_time=end_time,
        total_questions=len(questions)
    )

    await message.answer(
        f"Тест башталды! Убакыт: {duration} мүнөт. Ийгилик!",
        reply_markup=types.ReplyKeyboardRemove()
    )

    user_id = message.from_user.id
    task = asyncio.create_task(test_timer(user_id, message.chat.id, state, duration))
    active_timers[user_id] = task

    await send_question(message, state)

async def send_question(message_or_callback, state: FSMContext):
    data = await state.get_data()
    questions = load_questions()
    index = data.get("current_index", 0)

    if not questions or index >= len(questions):
        target = message_or_callback.message if isinstance(message_or_callback, types.CallbackQuery) else message_or_callback
        await target.answer("⚠️ Суроо табылган жок. Тестти кайра баштоо үчүн /start басыңыз.")
        return

    try:
        q_data = questions[index]
        inline_keyboard = []
        for i, opt in enumerate(q_data["options"]):
            inline_keyboard.append([InlineKeyboardButton(text=str(opt), callback_data=f"answer_{i}")])

        keyboard = InlineKeyboardMarkup(inline_keyboard=inline_keyboard)
        text = f"Суроо {index + 1} / {len(questions)}\n\n{q_data['question']}"

        if isinstance(message_or_callback, types.CallbackQuery):
            try:
                msg = await message_or_callback.message.edit_text(text, reply_markup=keyboard, parse_mode=None)
            except TelegramBadRequest as e:
                if "message is not modified" in str(e):
                    return
                msg = await message_or_callback.message.answer(text, reply_markup=keyboard, parse_mode=None)
        else:
            msg = await message_or_callback.answer(text, reply_markup=keyboard, parse_mode=None)

        await state.update_data(last_question_msg_id=msg.message_id)
        await state.set_state(TestState.answering)
    except Exception as e:
        target = message_or_callback.message if isinstance(message_or_callback, types.CallbackQuery) else message_or_callback
        await target.answer(f"⚠️ {index + 1}-суроону жүктөөдө ката кетти: {e}")

@dp.callback_query(TestState.answering, F.data.startswith("answer_"))
async def process_answer(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    if await check_and_enforce_timeout(callback.from_user.id, callback.message.chat.id, state):
        return

    selected_option = int(callback.data.split("_")[1])
    data = await state.get_data()

    questions = load_questions()
    index = data.get("current_index", 0)
    score = data.get("score", 0)
    wrong_answers = data.get("wrong_answers", [])

    if not questions or index >= len(questions):
        await callback.message.answer("⚠️ Тест маалыматтары жаңыланган. Кайра баштоо үчүн /start басыңыз.")
        await state.clear()
        return

    try:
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

        try:
            await callback.message.edit_text(feedback_text, reply_markup=next_keyboard, parse_mode=None)
        except TelegramBadRequest as e:
            if "message is not modified" not in str(e):
                await callback.message.answer(feedback_text, reply_markup=next_keyboard, parse_mode=None)

        await state.set_state(TestState.viewing_feedback)
    except Exception as e:
        await callback.message.answer(f"⚠️ {index + 1}-суроону текшерүүдө ката кетти: {e}")

@dp.callback_query(TestState.viewing_feedback, F.data == "next_question")
async def go_to_next_question(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    if await check_and_enforce_timeout(callback.from_user.id, callback.message.chat.id, state):
        return

    data = await state.get_data()
    questions = load_questions()
    index = data.get("current_index", 0)

    if index < len(questions):
        await send_question(callback, state)
    else:
        await finish_test_logic(callback.from_user.id, callback.message.chat.id, state, callback=callback)

@dp.callback_query()
async def fallback_callback_handler(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    current_state = await state.get_state()
    if current_state is None:
        await callback.message.answer("⚠️ Тест сессиясы аяктаган же жаңыланган. Тестти баштоо үчүн /start басыңыз.")

async def finish_test_logic(user_id: int, chat_id: int, state: FSMContext, callback: types.CallbackQuery = None, is_timeout: bool = False):
    if user_id in active_timers:
        active_timers[user_id].cancel()
        del active_timers[user_id]

    data = await state.get_data()
    if not data:
        return

    full_name = data.get("full_name", "Белгисиз")
    score = data.get("score", 0)
    questions = load_questions()
    total = len(questions) if questions else data.get("total_questions", 0)
    wrong_answers = data.get("wrong_answers", [])

    percentage, grade = calculate_grade(score, total)

    header = "⏰ Убакыт бүттү! Тест автоматтык түрдө аяктады.\n\n" if is_timeout else "✅ Тест аяктады!\n\n"
    result_text = (
        f"{header}"
        f"Жыйынтык: {total} суроодон {score} туура таптыңыз ({percentage}%).\n"
        f"🎓 Сиздин бааңыз: {grade}"
    )

    if callback:
        try:
            await callback.message.edit_text(result_text, parse_mode=None)
        except TelegramBadRequest:
            await callback.message.answer(result_text, parse_mode=None)
    else:
        last_msg_id = data.get("last_question_msg_id")
        if last_msg_id:
            try:
                await bot.edit_message_reply_markup(chat_id=chat_id, message_id=last_msg_id, reply_markup=None)
            except Exception:
                pass
        await bot.send_message(chat_id=chat_id, text=result_text, parse_mode=None)

    status_note = " (Убакыт бүтүп калды)" if is_timeout else ""
    admin_report = (
        f"Жаңы тест жыйынтыгы!{status_note}\n\n"
        f"Аты-жөнү, классы: {full_name}\n"
        f"Топтогон баллы: {score} / {total} ({percentage}%)\n"
        f"Алган баасы: {grade}\n"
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

    admin_id_clean = ADMIN_ID.strip() if ADMIN_ID else ""
    if admin_id_clean:
        try:
            for i in range(0, len(admin_report), 4000):
                await bot.send_message(chat_id=int(admin_id_clean), text=admin_report[i:i+4000], parse_mode=None)
        except Exception as e:
            print(f"Мугалимге билдирүү жиберүүдө ката кетти: {e}")

    await state.clear()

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
    await start_web_server()
    print("Бот жана веб-сервер ишке кирди...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
