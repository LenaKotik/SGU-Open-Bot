import encodings.utf_8 as encoding
import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from html import escape, unescape
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

import requests
import telegram as tg
import telegram.ext as ext

import MAXraspisanie as sgu
from bot_config import TOKEN, admin_id, max_token


msc = timezone(timedelta(hours=3), "MOSCOW")

STATE_GROUP, STATE_SUBGROUP, STATE_TIME, STATE_FEEDBACK ,STATE_LECTOR, STATE_ANECDOTE, STATE_ANTI_FEEDBACK, STATE_LISTUPDATE, STATE_OTHER = range(9)

user_states : dict[int, int] = {}
user_groups : dict[int, str] = {}
user_subgroups : dict[int, int] = {}
user_force : dict[int, bool] = {}
user_lector : dict[int, str] = {}

user_cache = []

subgroup_prompts = ["Вся группа", "(1) Первая", "(2) Вторая", "(3) Третья"]
time_prompts = ["Сегодня", "Завтра", "Вся неделя", "Вся след. неделя"]

_directory_cache: dict[str, tuple[dict[str, int], datetime]] = {}
SOURCE_ERRORS = (requests.RequestException, ValueError)


def _get_directory(name, load):
    now = datetime.now(msc)
    cached = _directory_cache.get(name)
    if cached is not None and cached[1] > now:
        return cached[0]
    entries = load()
    expires = datetime.combine(now.date() + timedelta(days=7), time(), msc)
    _directory_cache[name] = (entries, expires)
    return entries


def get_group_ids():
    return _get_directory("groups", sgu.getGroupIds)


def get_lector_ids():
    return _get_directory("teachers", sgu.getLectors)


FAVOURITES_PATH = Path("data/favourites.json")
_favourites_cache: dict[int, list[str]] | None = None


def get_favourites() -> dict[int, list[str]] | None:
    global _favourites_cache
    if _favourites_cache is None:
        try:
            contents = json.loads(FAVOURITES_PATH.read_text(encoding="utf-8"))
            if not isinstance(contents, dict) or any(
                not isinstance(groups, list) or not all(isinstance(group, str) for group in groups)
                for groups in contents.values()
            ):
                raise ValueError("Неверный формат избранного")
            _favourites_cache = {int(user_id): groups for user_id, groups in contents.items()}
        except FileNotFoundError:
            _favourites_cache = {}
        except (OSError, ValueError):
            logging.warning("Не удалось прочитать файл избранного")
    return _favourites_cache


def save_favourites(favourites: dict[int, list[str]]) -> bool:
    global _favourites_cache
    temporary_path = None
    try:
        FAVOURITES_PATH.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=FAVOURITES_PATH.parent, delete=False) as file:
            temporary_path = Path(file.name)
            json.dump(favourites, file, ensure_ascii=False)
        temporary_path.replace(FAVOURITES_PATH)
    except OSError:
        logging.warning("Не удалось сохранить файл избранного")
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                logging.warning("Не удалось удалить временный файл избранного")
        return False
    _favourites_cache = favourites
    return True


def get_funny_number(s : int) -> str:
    return str(s)+'0️⃣'[1:] # Не спрашивай

def get_greeting() -> str:
    now = datetime.now(msc).hour
    if (now >= 6) and (now < 12):
        return "🥱 Доброе утро!"
    elif (now >= 12) and (now < 17):
        return "🤠 Добрый день!"
    elif (now >= 17) and (now < 21):
        return "🧐 Добрый вечер!"
    else:
        return "😴 Доброй ночи!"

def _lesson_text(value: str | None) -> str:
    return escape(" ".join((value or "").split()), quote=False)


def display_lesson(lesson: sgu.Lesson, show_groups: bool = False) -> str:
    subject = _lesson_text(lesson.subject_name)
    if show_groups and lesson.groups:
        subject += "(" + "+".join(_lesson_text(group) for group in lesson.groups) + ")"
    subgroup = lesson.subgroup_id
    label = subgroup_prompts[subgroup] if 0 <= subgroup < len(subgroup_prompts) else f"Подгруппа {subgroup}"
    return (
        f"{get_funny_number(lesson.number)} пара ---------- <b>{subject}</b>\n"
        f"<u>{_lesson_text(lesson.time_start)}-{_lesson_text(lesson.time_end)}</u>  ---------- "
        f"{_lesson_text(lesson.lesson_type)} - {_lesson_text(lesson.lector)}\n"
        f"<i>{_lesson_text(lesson.location)}</i> ---------- [{label}]"
    )


logging.basicConfig(level=logging.WARNING)
NOTIFY = 35
logging.addLevelName(NOTIFY, "NOTIFY")
def logUserAction(action : str):
    def deco(func):
        async def w(update : tg.Update, context):
            logging.log(NOTIFY,f"@{update.effective_user.username}({update.effective_user.id}) used \"{action}\"!") # TODO: add verbosity env param
            await func(update, context)
        return w
    return deco

def adminOnlyAction(func):
    async def w(update : tg.Update, context):
        if not (str(update.effective_user.id) == admin_id):
            return # danger
        await func(update, context)
    return w

def transition(user : tg.User, state : int):
    global user_states
    user_states[user.id] = state

def cuts(length: int, size: int):
    for start in range(0, length, size):
        yield start, min(start + size, length)


def _timetable_dates(interval: str, today: date) -> tuple[date, date]:
    if interval == "Сегодня":
        return today, today
    if interval == "Завтра":
        tomorrow = today + timedelta(days=1)
        return tomorrow, tomorrow
    monday = today - timedelta(days=today.weekday())
    if interval == "Вся след. неделя":
        monday += timedelta(days=7)
    return monday, monday + timedelta(days=6)


def get_timetable(
    group: str, subgroup: int, time_interval: str, force: bool = False, is_lector: bool = False
) -> str:
    start, end = _timetable_dates(time_interval, datetime.now(msc).date())
    timetable, from_archive = get_full_timetable(group, start, end, force, is_lector)
    if timetable is None:
        return "<b>не удалось 😖</b>"

    weekly = start != end
    interval = time_interval.replace("я", "ю") if weekly else time_interval
    heading = "Вот расписание"
    if not is_lector:
        heading += f" для группы <b>{escape(group)}</b> [{subgroup_prompts[subgroup]}]"
    heading += f" на <i>{interval}</i>:"
    if from_archive:
        heading = "👾 Достаю расписание из архива...\n" + heading

    sections = []
    for day, lessons in sorted(timetable.items()):
        day_date = date.fromisoformat(day)
        if not start <= day_date <= end:
            continue
        selected = [
            display_lesson(lesson, is_lector)
            for lesson in lessons
            if subgroup == 0 or lesson.subgroup_id in (0, subgroup)
        ]
        if not selected:
            continue
        if weekly:
            weekday = sgu.WEEKDAY[day_date.weekday()]
            sections.append(f"{'-' * 15}\n💠 <b>{weekday}</b>    <i>{day}</i>:")
        sections.extend(selected)
    return "\n\n".join([heading, *(sections or ["🥳 Ураааа пар нет"])])


def split_timetable_message(text: str) -> tuple[list[str], str | None]:
    limit = tg.constants.MessageLimit.MAX_TEXT_LENGTH
    # Paragraphs are produced by get_timetable and contain complete HTML tags.
    paragraphs = text.split("\n\n")
    if any(len(part) > limit for part in paragraphs):
        plain = unescape(re.sub(r"</?[biu]>", "", text))
        return [plain[start:end] for start, end in cuts(len(plain), limit)], None

    chunks = [paragraphs[0]]
    for part in paragraphs[1:]:
        if len(chunks[-1]) + 2 + len(part) <= limit:
            chunks[-1] += "\n\n" + part
        else:
            chunks.append(part)
    return chunks, tg.constants.ParseMode.HTML


@logUserAction(action="/help")
async def help(update : tg.Update, context : ext.ContextTypes.DEFAULT_TYPE):
    keyboard = [[tg.InlineKeyboardButton("назад", callback_data="menu")]]
    myname = context.bot.username
    await update.effective_user.send_message(f"😀 привет! меня зовут <s>%%%%%%</s>, приятно познакомиться! я был разработан <s>%%%%%%%%%%</s> для <s>%%%%%% студентам</s> 👾 расписания в СГУ!\n\nты можешь общаться со мной напрямую или ввести мой тэг вместе с группой и подгруппой (цифрой) в любом чате, чтобы поделиться расписанием с друзьями!\n\nвот так:\n<code>@{myname} 24-КПКД-1 2</code>\n(нажми, чтобы скопировать)\n\nесли у тебя возникнут проблемы, просто перезапусти меня (для этого введи /start)\n\nесли хочешь узнать анекдот дня, пиши /update. почему именно update? это грустная история…\n\nты можешь сообщать о проблемах, багах и предложениях моим разработчикам по этому тэгу: <tg-spoiler>0YPQvNC90YvQudC00L7RhdGD0Y8/</tg-spoiler> (или просто используй /feedback)\n\nпиши в любое время, они обязательно ответят! (нет)"
                                       , parse_mode=tg.constants.ParseMode.HTML
                                       , reply_markup=tg.InlineKeyboardMarkup(keyboard))

the_evil_list = {
    "6543981357" : "Не нахваливай себя почем зря, ты не так хорош как ты сейчас в себе уверен, твои методы глупы и наивны, как и твой посыл - в этой схватке разумов тебе никогда не выйти победителем, даже не пытайся"
}
@logUserAction(action="/start")
async def start(update : tg.Update, context):
    if not (update.effective_user in user_cache):
        user_cache.append(update.effective_user)
    favourites = get_favourites() or {}
    keyboard = [[tg.InlineKeyboardButton("Я преподаватель", callback_data="melector")]]
    keyboard.extend(
        [tg.InlineKeyboardButton(group, callback_data=group)]
        for group in favourites.get(update.effective_user.id, [])
    )
    usr_id = str(update.effective_user.id)
    if usr_id in the_evil_list:
        await update.effective_user.send_message(the_evil_list[usr_id], reply_markup=tg.ReplyKeyboardRemove())
    else:
        await update.effective_user.send_message(get_greeting(), reply_markup=tg.ReplyKeyboardRemove())
    await update.effective_user.send_message("веди группу (например: 25-КПКД-1)", reply_markup=tg.InlineKeyboardMarkup(keyboard))
    transition(update.effective_user, STATE_GROUP)

@logUserAction(action="/feedback")
async def feedback(update : tg.Update, context):
    message = update.message
    if not admin_id:
        await message.reply_text("Обратная связь сейчас недоступна.")
        return
    await message.reply_text("следующее сообщение, которое ты напишешь, будет отправлено моим разработчикам 🛸\n\nпринимаются: предложения (по поводу меня), баги (мои), угрозы (не мне), мемы (смешные)", reply_markup=tg.ReplyKeyboardRemove())
    transition(message.from_user, STATE_FEEDBACK)

anecdote = "Анекдота пока нет, попробуй позже"
@adminOnlyAction
async def set_update(update : tg.Update, context : ext.ContextTypes.DEFAULT_TYPE):
    message = update.message
    await message.reply_text("веди анедот", reply_markup=tg.ReplyKeyboardRemove())
    transition(message.from_user, STATE_ANECDOTE)

personal_message_cache = ""
@adminOnlyAction
async def send_personal(update : tg.Update, context : ext.ContextTypes.DEFAULT_TYPE):
    global personal_message_cache
    personal_message_cache = context.args[0]
    await update.message.reply_text("веди сообщение для "+personal_message_cache, reply_markup=tg.ReplyKeyboardRemove())
    transition(update.effective_user, STATE_ANTI_FEEDBACK)

@adminOnlyAction    
async def send_global(update : tg.Update, context : ext.ContextTypes.DEFAULT_TYPE):
    global personal_message_cache
    personal_message_cache = "__all__"
    await update.message.reply_text("веди сообщение для "+personal_message_cache, reply_markup=tg.ReplyKeyboardRemove())
    transition(update.effective_user, STATE_ANTI_FEEDBACK)

@adminOnlyAction    
async def update_list(update : tg.Update, context : ext.ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("отправтэ файл")
    transition(update.effective_user, STATE_LISTUPDATE)

@logUserAction(action="/update")
async def update(update : tg.Update, context : ext.ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("✴ Анекдот дня:\n"+anecdote)
#    text = context.args[0].upper()
#    user_force[update.message.from_user.id] = True
#    return await try_group(text, update.message.from_user)

@adminOnlyAction
async def getlog(update :tg.Update, context):
    result = '\n'.join(map(
        lambda x: f"@{x.username} ({x.id})"
        , user_cache
    ))
    for start, end in cuts(len(result), tg.constants.MessageLimit.MAX_TEXT_LENGTH):
        await update.message.reply_text(result[start:end])

@adminOnlyAction
async def makebackups(update: tg.Update, context: ext.ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("варим бэкапы...")
    try:
        count = make_backups()
    except SOURCE_ERRORS:
        logging.warning("Не удалось загрузить справочники для архива расписания")
        await update.message.reply_text("Не удалось обновить архив расписания")
        return
    await update.message.reply_text(f"Обновлено расписаний: {count}")


@dataclass(frozen=True)
class CachedSchedule:
    start: date
    end: date
    timetable: dict[str, list[sgu.Lesson]]
    fresh_until: datetime
    archive_until: datetime


_timetable_cache: dict[tuple[bool, str], list[CachedSchedule]] = {}


def get_full_timetable(
    entity: str, from_: date, to: date, force: bool = False, is_lector: bool = False
) -> tuple[dict[str, list[sgu.Lesson]] | None, bool]:
    now = datetime.now(msc)
    key = (is_lector, entity)
    entries = [entry for entry in _timetable_cache.get(key, []) if entry.archive_until > now]
    if entries:
        _timetable_cache[key] = entries
    else:
        _timetable_cache.pop(key, None)
    archive = next((entry for entry in entries if entry.start <= from_ <= to <= entry.end), None)
    if not force and archive is not None and archive.fresh_until > now:
        return archive.timetable, False

    try:
        if is_lector:
            timetable = sgu.getLectorTimetable(int(entity), from_, to)
        else:
            group_id = get_group_ids().get(entity)
            if group_id is None:
                return None, False
            timetable = sgu.getTimetable(group_id, from_, to)
    except SOURCE_ERRORS as error:
        logging.warning("Не удалось загрузить расписание (%s)", type(error).__name__)
        return (archive.timetable if archive is not None else None), True

    today = now.date()
    next_monday = today + timedelta(days=7 - today.weekday())
    _timetable_cache[key] = [
        CachedSchedule(
            from_, to, timetable,
            datetime.combine(next_monday, time(), msc),
            datetime.combine(today + timedelta(days=7), time(), msc),
        ),
        *(entry for entry in entries if (entry.start, entry.end) != (from_, to)),
    ]
    return timetable, False


def verify_group(group: str, do_re: bool = True) -> bool:
    if do_re and not re.fullmatch(r"\d{2}\-(?:[а-яА-ЯёЁ\-\d]{1,15})", group):
        return False
    return group in get_group_ids()


def drop_cache():
    _timetable_cache.clear()
    _directory_cache.clear()


def make_backups():
    _directory_cache.clear()
    groups = get_group_ids()
    teachers = get_lector_ids()
    today = datetime.now(msc).date()
    start = today - timedelta(days=today.weekday())
    end = start + timedelta(days=13)
    count = 0
    for is_lector, entities in ((False, groups), (True, teachers.values())):
        for entity in entities:
            timetable, from_archive = get_full_timetable(str(entity), start, end, force=True, is_lector=is_lector)
            if timetable is not None and not from_archive:
                count += 1
    return count


async def state_group_handler(message : tg.Message):
    text = message.text.upper()
    return await try_group(text, message.from_user)

async def try_group(text : str, usr : tg.User): # specific extraction for '/update' implementation
    try:
        group_exists = verify_group(text)
    except SOURCE_ERRORS:
        await usr.send_message("Не удалось загрузить список групп. Попробуй позже.")
        return
    if not group_exists:
        await usr.send_message("земля пухом лошпед, проблемы со скилом ❌ (неправильный ввод, пиши через дефис, а ещё возможно название твоей группы в максе написано по-другому. например 24-АП стали 24-АП-1)")
        return
    user_groups[usr.id] = text
    await to_state_subgroup(usr)

async def to_state_lector(user : tg.User):
    await user.send_message("рады вас видеть! введите фамилию")
    transition(user, STATE_LECTOR)

async def state_lector_handler(message : tg.Message):
    surname = message.text.strip().casefold()
    try:
        teachers = get_lector_ids()
    except SOURCE_ERRORS:
        await message.reply_text("Не удалось загрузить список преподавателей. Попробуй позже.")
        return
    keyboard = [
        [tg.InlineKeyboardButton(name, callback_data=f"lec:{teacher_id}")]
        for name, teacher_id in teachers.items()
        if surname and surname in name.casefold()
    ]
    if (keyboard == []):
        return await message.reply_text("таких не знаем", reply_markup=tg.InlineKeyboardMarkup([[tg.InlineKeyboardButton("назад", callback_data="menu")]]))
    await message.reply_text("вот что я нашёл:", reply_markup=tg.InlineKeyboardMarkup(keyboard))


async def to_state_subgroup(user : tg.User):
    await user.send_message("клас б веди подгрупу", reply_markup=tg.ReplyKeyboardMarkup([subgroup_prompts]))
    user_lector[user.id] = ""
    transition(user, STATE_SUBGROUP)

async def state_subgroup_handler(message : tg.Message):
    if not (message.text in subgroup_prompts):
        await message.reply_text("не")
        return
    user_subgroups[message.from_user.id] = subgroup_prompts.index(message.text)
    await to_state_time(message.from_user)

async def to_state_time(user : tg.User):
    await user.send_message("имбо выбер и врем", reply_markup=tg.ReplyKeyboardMarkup([time_prompts]))
    transition(user, STATE_TIME)

async def state_time_handler(message : tg.Message):
    if not (message.text in time_prompts):
        await message.reply_text("не")
        return
    force = user_force[message.from_user.id] if (message.from_user.id in user_force) else False
    is_lector = (message.from_user.id in user_lector) and (user_lector[message.from_user.id] != "")
    reply_keyboard = [
        [tg.InlineKeyboardButton("назад", callback_data="menu")]
    ]
    result = ''
    if not is_lector:
        reply_keyboard.append([tg.InlineKeyboardButton("сохранить группу", callback_data="save")])
        result = get_timetable(user_groups[message.from_user.id], user_subgroups[message.from_user.id], message.text, force, is_lector=False)
    else:
        result = get_timetable(user_lector[message.from_user.id], 0, message.text, force=False, is_lector=True)
    user_force[message.from_user.id] = False
    chunks, parse_mode = split_timetable_message(result)
    for index, chunk in enumerate(chunks):
        markup = tg.InlineKeyboardMarkup(reply_keyboard) if index == len(chunks) - 1 else None
        await message.reply_text(chunk, reply_markup=markup, parse_mode=parse_mode)


async def state_feedback_handler(message : tg.Message, context : ext.ContextTypes.DEFAULT_TYPE):
    await context.bot.send_message(admin_id, f"<i>пользователь @{message.from_user.username} ({message.from_user.id}) оставил отзыв:</i>", parse_mode=tg.constants.ParseMode.HTML)
    await message.forward(admin_id)
    transition(message.from_user, STATE_OTHER)
    await message.reply_text("готово 🦔")

async def state_anti_feedback_handler(message : tg.Message, context : ext.ContextTypes.DEFAULT_TYPE):
    global personal_message_cache
    if personal_message_cache == "":
        await message.reply_text("sosal?")
        return
    elif personal_message_cache == "__all__":
        for u in user_cache:
            try:
                await message.copy(u.id)
            except:
                await message.reply_text(f"@{u.username} ({u.id}) слился!")
    else:
        await context.bot.send_message(personal_message_cache, "<i>вам оставлено сообщение от разработчиков, проверьте, вдруг там что-то важное:</i>", parse_mode=tg.constants.ParseMode.HTML)
        await message.copy(personal_message_cache)
    personal_message_cache = ""
    transition(message.from_user, STATE_OTHER)
    await message.reply_text("готово 🦔")

async def state_anecdote_handler(message : tg.Message):
    global anecdote
    if not (str(message.from_user.id) == admin_id):
        return # danger
    anecdote = message.text
    await message.reply_text("спасибо, отец, очень смешно")

async def state_listupdate_handler(message : tg.Message):
    global user_cache, user_states
    file_in = await message.document.get_file()
    buffer = await file_in.download_as_bytearray()
    text = encoding.decode(buffer)[0]
    for line in text.splitlines():
        m = re.match(r"@(.+) \((\d+)\)", line)
        if m:
            u_id = int(m.group(2))
            if u_id in user_states: # user already logged
                continue
            user_cache.append(tg.User(u_id, '', False, None, m.group(1)))
    await message.reply_text("Получилось! (наверное) 🎆")

async def message_handler(update : tg.Update, context : ext.ContextTypes.DEFAULT_TYPE):
    message = update.message
    if not (message.from_user.id in user_states):
        pass #TODO: handle error
        return
    match user_states[message.from_user.id]:
        case 0: # STATE_GROUP
            await state_group_handler(message)
        case 1: # STATE_SUBGROUP
            await state_subgroup_handler(message)
        case 2: # STATE_TIME
            await state_time_handler(message)
        case 3: # STATE_FEEDBACK
            await state_feedback_handler(message, context)
        case 4: # STATE_LECTOR
            await state_lector_handler(message)
        case 5: # STATE_ANECDOTE
            await state_anecdote_handler(message)
        case 6: # STATE_ANTI_FEEDBACK
            await state_anti_feedback_handler(message, context)
        case 7: # STATE_LISTUPDATE
            pass
        case _: # STATE_OTHER
            pass
    
async def nontext_message_handler(update : tg.Update, context):
    message = update.message
    if not (message.from_user.id in user_states):
        pass #TODO: handle error
        return
    match user_states[message.from_user.id]:
        case 3: # STATE_FEEDBACK
            await state_feedback_handler(message, context)
        case 6: # STATE_ANTI_FEEDBACK
            await state_anti_feedback_handler(message, context)
        case 7: # STATE_LISTUPDATE
            await state_listupdate_handler(message)
        case _:
            pass
async def callback_handler(update : tg.Update, context):
    query = update.callback_query
    if query.data == "menu":
        await query.answer("pom pom")
        return await start(update, context)
    elif query.data == "save":
        user_id = query.from_user.id
        group = user_groups.get(user_id)
        favourites = get_favourites()
        if group is None or favourites is None:
            await query.answer("что-то пошло не так")
            return
        saved = favourites.get(user_id, [])
        if group in saved:
            await query.answer("Ты уже сохранял эту группу!")
            return
        if save_favourites({**favourites, user_id: [*saved, group]}):
            await query.answer("Группа сохранена!")
        else:
            await query.answer("Не удалось сохранить группу")
    elif query.data == "melector": # препод
        await query.answer()
        await to_state_lector(query.from_user)
    elif query.data.startswith("lec:"): # выбор препода
        await query.answer()
        user_lector[query.from_user.id] = query.data.removeprefix("lec:")
        await to_state_time(query.from_user)
    else:
        try:
            group_exists = verify_group(query.data)
        except SOURCE_ERRORS:
            await query.answer("Не удалось загрузить список групп")
            return
        if group_exists:
            user_groups[query.from_user.id] = query.data
            await query.answer()
            await to_state_subgroup(query.from_user)
        else:
            await query.answer("Группа не найдена")


async def inline_handler(update: tg.Update, context):
    query = update.inline_query
    parts = query.query.split()
    if not 1 <= len(parts) <= 2:
        await query.answer([])
        return
    group = parts[0].upper()
    try:
        subgroup = int(parts[1]) if len(parts) == 2 else 0
        valid = 0 <= subgroup < len(subgroup_prompts) and verify_group(group, do_re=False)
    except SOURCE_ERRORS:
        valid = False
    if not valid:
        await query.answer([])
        return

    if update.effective_user not in user_cache:
        user_cache.append(update.effective_user)
    greet = get_greeting() + "\n"
    results = []
    for period in time_prompts:
        chunks, parse_mode = split_timetable_message(greet + get_timetable(group, subgroup, period))
        results.append(tg.InlineQueryResultArticle(
            id=str(uuid4()),
            title=period,
            input_message_content=tg.InputTextMessageContent(chunks[0], parse_mode=parse_mode),
        ))
    await query.answer(results)


def main():
    missing = [name for name, value in (("TOKEN", TOKEN), ("MAX_TOKEN", max_token)) if not value]
    if missing:
        raise SystemExit("Задайте переменные окружения: " + ", ".join(missing))
    app = ext.ApplicationBuilder().concurrent_updates(True).token(TOKEN).build()
    app.add_handler(ext.CommandHandler("start", start))
    app.add_handler(ext.CommandHandler("help", help))
    app.add_handler(ext.CommandHandler("feedback", feedback))
    app.add_handler(ext.CommandHandler("update", update))
    app.add_handler(ext.CommandHandler("set_update", set_update))
    app.add_handler(ext.CommandHandler("send_personal", send_personal, has_args=1))
    app.add_handler(ext.CommandHandler("send_global", send_global))
    app.add_handler(ext.CommandHandler("getlog", getlog))
    app.add_handler(ext.CommandHandler("makebackups", makebackups, has_args=0))
    app.add_handler(ext.CommandHandler("update_list", update_list))
    app.add_handler(ext.MessageHandler(ext.filters.TEXT, message_handler))
    app.add_handler(ext.MessageHandler(ext.filters.ALL, nontext_message_handler))
    app.add_handler(ext.CallbackQueryHandler(callback_handler))
    app.add_handler(ext.InlineQueryHandler(inline_handler, pattern=r"^\s*\d{2}\-(?:[а-яА-ЯёЁ\-\d]{1,15})(?:\s+\d)?\s*$"))

    app.run_polling(drop_pending_updates=False) # серверная доставалка
    


if __name__ == "__main__":
    logging.log(NOTIFY, "started at "+datetime.now().isoformat())
    main()
