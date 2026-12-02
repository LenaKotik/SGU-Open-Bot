import telegram as tg
import telegram.ext as ext
#import SGUraspisanie as sgu # старый модуль (расписание с сайта)
import MAXraspisanie as sgu # новый модуль, расписание через макс
import re
import json
import logging
from uuid import uuid4
from datetime import date, time, datetime, timedelta, timezone
from bot_config import TOKEN, admin_id
import encodings.utf_8 as encoding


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

_group_id_cache = {}
_group_id_cache_expiration = 0
def get_group_ids():
    global _group_id_cache, _group_id_cache_expiration
    if (not _group_id_cache) or (_group_id_cache_expiration < datetime.now(msc)):
        _group_id_cache = map_keys((lambda s: s.upper()), sgu.getGroupIds())
        td = date.today()
        _group_id_cache_expiration = datetime.combine(td+timedelta(days=(7)), time(), msc) # once a week
    return _group_id_cache

_lector_id_cache = {}
_lector_id_cache_expiration = 0
def get_lector_ids():
    global _lector_id_cache, _lector_id_cache_expiration
    if (not _lector_id_cache) or (_lector_id_cache_expiration < datetime.now(msc)):
        _lector_id_cache = sgu.getLectors()
        td = date.today()
        _lector_id_cache_expiration = datetime.combine(td+timedelta(days=(7)), time(), msc) # once a week
    return _lector_id_cache

_favourites_cache = None
_favourites_cache_expiration = 0

def map_keys(func, in_ : dict) -> dict:
    out_ = {}
    for k in in_.keys():
        out_[func(k)] = in_[k]
    return out_

def get_favourites() -> dict[int, str]:
    global _favourites_cache, _favourites_cache_expiration
    if (not _favourites_cache): # Do not check for expiration, this is done in the save_favourites
        decoder = json.decoder.JSONDecoder()
        #_favourites_cache_expiration = datetime.now(msc) + timedelta(minutes=5) # once per 5 mins
        try:
            with open("data/favourites.json", 'r', encoding="utf-8") as file: _favourites_cache = map_keys(int, decoder.decode(file.read()))
        except (FileNotFoundError, json.decoder.JSONDecodeError):
            _favourites_cache = None
    return _favourites_cache;

def save_favourites() -> bool: # flush data to file every
    global _favourites_cache#, _favourites_cache_expiration
    #if (_favourites_cache_expiration < datetime.now(msc)):
    encoder = json.encoder.JSONEncoder()
    try:
        with open("data/favourites.json", 'w', encoding="utf-8") as file:
            file.write(encoder.encode(_favourites_cache))
        return True
    except (FileNotFoundError, json.decoder.JSONDecodeError):
        return False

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

def display_lesson(lesson : sgu.Lesson, show_groups : bool = False) -> str: # Для кого писал реализацию? Зачем? Всё равно все пере{drach.pro}ивать под смайлки и парсеры...
    return f"{get_funny_number(lesson.number)} пара ---------- <b>{lesson.subject_name}{('('+'+'.join(lesson.groups)+')') if show_groups else ''}</b>\n<u>{lesson.time_start}-{lesson.time_end}</u>  ---------- {lesson.lesson_type} - {lesson.lector}\n<i>{lesson.location}</i> ---------- [{subgroup_prompts[lesson.subgroup_id]}]"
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

def cuts(l : int, s : int):
    li = []
    for x in range(0, l, s):
        li.append((x,x+s))
    li[-1] = (li[-1][0], l)
    return li

def get_timetable(group : str, subgroup : int, time_interval : str, force : bool = False, is_lector : bool = False) -> str:
    global full_timetable_failure_flag
    
    from_, to = 0, 0
    match time_interval:
        case "Сегодня":
            from_ = datetime.now(msc).date()
            to = from_
        case "Завтра":
            from_ = datetime.now(msc).date() + timedelta(days=1)
            to = from_
        case "Вся неделя":
            from_ = datetime.now(msc).date()
            from_ -= timedelta(days=from_.weekday())
            to = from_ + timedelta(days=6)
        case "Вся след. неделя":
            from_ = datetime.now(msc).date()
            from_ -= timedelta(days=from_.weekday())
            from_ += timedelta(days=7)
            to = from_ + timedelta(days=6)

    timetable = get_full_timetable(group, from_, to, force, is_lector)
    #print(_full_timetable_cache)
    #print(10*'-')
    #print(_full_timetable_cache_lt)
    
    def display_lessons(day: str, lessons : list[sgu.Lesson]):
        if len(lessons) == 0:
            return ""
        res = ("\n\n".join(map((lambda les: display_lesson(les, is_lector)),lessons)))
        if day=="":
            return res
        return  f"{('-'*15)}\n💠 <b>{sgu.WEEKDAY[date.fromisoformat(day).weekday()]}</b>    <i>{day}</i>:\n\n" + res
    result = f"на <i>{time_interval.replace('я','ю') if 'недел' in time_interval else time_interval}</i>:\n\n" # лмао падежи просто имба
    if not is_lector:
        result = f"Вот расписание для группы <b>{group}</b> [{subgroup_prompts[subgroup]}] " + result
    else:
        result = "Вот расписание " + result
    if full_timetable_failure_flag:
        if not timetable:
            return "<b>не удалось 😖</b>" 
        result = "👾 Достаю расписание из архива...\n" + result
    subgroup_filtr = lambda l: subgroup == 0 or l.subgroup_id == 0 or l.subgroup_id == subgroup
    if ("неделя" in time_interval):
        result += '\n\n'.join(filter((lambda s: s!=""), map(
            lambda w_l: display_lessons(w_l[0], list(filter(subgroup_filtr,w_l[1]))),
            filter(
                lambda w_l : (from_ <= date.fromisoformat(w_l[0])) and (to >= date.fromisoformat(w_l[0]))
            ,timetable.items()
        ))))
    else:
        if not len(timetable[from_.isoformat()]): # пар нет ! 
            result += "🥳 Ураааа пар нет" # TODO: send funny sticker, message_effect_id ="5046509860389126443"
        else: # пары есть.....
            result += display_lessons("", list(filter(subgroup_filtr, timetable[from_.isoformat()])))
    return result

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
    fv = get_favourites()
    keyboard = [[]]
    if (fv) and (update.effective_user.id in fv):
        keyboard = list(map(lambda g: [tg.InlineKeyboardButton(g, callback_data=g)]
            ,fv[update.effective_user.id]))
    keyboard.insert(0,[tg.InlineKeyboardButton("Я преподаватель", callback_data="melector")])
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
async def makebackups(update : tg.Update, context : ext.ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("варим бэкапы...")
    tokn = "Bearer " + context.args[0]
    logging.log(NOTIFY, tokn)
    sgu.set_maxgov(tokn)
    cnt = make_backups()
    await update.message.reply_text(f"{cnt} groups done!")

_full_timetable_cache : dict[int, (dict, datetime)] = {} # hash -> tuple, first elem is the value, second is the expiration date
_full_timetable_cache_lt : dict[int, (dict, datetime)] = {} # long term version of cache
full_timetable_failure_flag : bool = False
def get_full_timetable(entity : str, from_ : date, to : date, force : bool = False, is_lector : bool = False):
    global _full_timetable_cache, _full_timetable_cache_lt, full_timetable_failure_flag
    full_timetable_failure_flag = False
    if (not force) and (entity in _full_timetable_cache):
        (value, expiration) = _full_timetable_cache[entity]
        #print(expiration.isoformat())
        #print(value)
        if (expiration > datetime.now(msc)): # not expired
            if from_.isoformat() in value and to.isoformat() in value: # check only ends, hopefully fe won't explode
                return value # return short term cache if possible
    try: # if no st cache, fetch from website
        result = {}
        if is_lector:
            result = sgu.getLectorTimetable(int(entity), from_, to)
        else:    
            group_id = get_group_ids()[entity]
            result = sgu.getTimetable(group_id, from_, to)
        td = date.today()
        _full_timetable_cache[entity] = (result, datetime.combine(td+timedelta(days=(7-td.weekday())), time(), msc)) # expire next monday at 00:00
        _full_timetable_cache_lt[entity] = (result, datetime.combine(td+timedelta(days=(7)), time(), msc)) # expire in 7 days at 00:00
        return result
    except Exception as e: # if could not fetch, try long term cache
        print(e)
        full_timetable_failure_flag = True
        if entity in _full_timetable_cache_lt:
            (value, expiration) = _full_timetable_cache_lt[entity]
            if (expiration > datetime.now(msc)): # not expired
                if from_.isoformat() in value and to.isoformat() in value: # check only ends, hopefully fe won't explode
                    return value
        return None

def verify_group(group : str, do_re = True) -> bool:
    if do_re:
        m = re.fullmatch(r"\d{2}\-(?:[а-яА-ЯёЁ\-\d]{1,15})", group)
        if not m:
            return False
    if not (group in get_group_ids()):
        return False
    return True

def drop_cache():
    global _full_timetable_cache, _full_timetable_cache_lt, _group_id_cache, _lector_id_cache
    _full_timetable_cache_lt = {}
    _full_timetable_cache = {}
    _group_id_cache = {}
    _lector_id_cache = {}

def make_backups():
    drop_cache() # !
    grs = get_group_ids().keys()
    ls = get_lector_ids().values() # update these guys
    from_ = date.today()
    from_ -= timedelta(days=from_.weekday())
    to = from_ + timedelta(days=14) # two weeks
    count = len(grs)
    def backup_entity(e, is_lector = False):
        try:
            get_full_timetable(e, from_, to, is_lector=is_lector)
        except Exception as ex:
            logging.log(logging.ERROR,  f"{e} failed: {ex}")
            count -= 1
        else:
            logging.log(NOTIFY,  f"{e} done!")
    for g in grs:
        backup_entity(g)
    for l in ls:
        backup_entity(str(l), True)
    return count

async def state_group_handler(message : tg.Message):
    text = message.text.upper()
    return await try_group(text, message.from_user)

async def try_group(text : str, usr : tg.User): # specific extraction for '/update' implementation
    if not verify_group(text):
        await usr.send_message("земля пухом лошпед, проблемы со скилом ❌ (неправильный ввод, пиши через дефис, а ещё возможно название твоей группы в максе написано по-другому. например 24-АП стали 24-АП-1)")
        return
    user_groups[usr.id] = text
    await to_state_subgroup(usr)

async def to_state_lector(user : tg.User):
    await user.send_message("рады вас видеть! введите фамилию")
    transition(user, STATE_LECTOR)

async def state_lector_handler(message : tg.Message):
    logging.log(NOTIFY, "nerd alert:"+message.text)
    lt = message.text.lower()
    ut = message.text.upper()
    ptrn = ".*"
    for i in range(len(message.text)):
        ptrn += f"[{ut[i]}{lt[i]}]"
    ptrn += ".*"
    keyboard = []
    #print(ptrn, "starting search")
    for name, id in get_lector_ids().items():
        m = re.match(ptrn, name)
        if m:
            keyboard.append([tg.InlineKeyboardButton(name, callback_data=f"lec:{id}")])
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
    l =tg.constants.MessageLimit.MAX_TEXT_LENGTH
    if len(result)>l:
        try:
            await message.reply_text(result[:l], parse_mode=tg.constants.ParseMode.HTML)
            await message.reply_text(result[l:], reply_markup=tg.InlineKeyboardMarkup(reply_keyboard), parse_mode=tg.constants.ParseMode.HTML) # it can't be longer than this, right?
            return
        except tg.error.BadRequest:
            await message.reply_text(result[:l])
            await message.reply_text(result[l:], reply_markup=tg.InlineKeyboardMarkup(reply_keyboard)) # if the html parser breaks we just don't use it, FIXME: this is absolute dogshit
            return

    await message.reply_text(result, reply_markup=tg.InlineKeyboardMarkup(reply_keyboard), parse_mode=tg.constants.ParseMode.HTML)
    #transition(message.from_user, STATE_OTHER)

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
        id_ = query.from_user.id
        fv = get_favourites()
        if not fv:
            await query.answer("что-то пошло не так")
            return
        if (id_ in fv): # что-то сохраняли
            if (user_groups[id_] in fv[id_]): # Уже сохранено это
                await query.answer("Ты уже сохранял эту группу!")
                return
            fv[id_].append(user_groups[id_]) # иначе добавляем
        else: # ниче не сохраняли
            fv[id_] = [user_groups[id_]] # создаем
        save_favourites()
        await query.answer("Группа сохранена!")
    elif query.data == "melector": # препод
        await query.answer()
        await to_state_lector(query.from_user)
    elif query.data.startswith("lec:"): # выбор препода
        await query.answer()
        user_lector[query.from_user.id] = query.data.removeprefix("lec:")
        await to_state_time(query.from_user)
    elif verify_group(query.data): # group info
        user_groups[query.from_user.id] = query.data
        await query.answer()
        await to_state_subgroup(query.from_user)

async def inline_handler(update : tg.Update, context):
    if not (update.effective_user in user_cache):
        user_cache.append(update.effective_user)
    inp = update.inline_query.query.split()
    group = inp[0].upper()
    subgroup = 0 # All
    if len(inp) > 1:
        subgroup = int(inp[1])
    if not verify_group(group, do_re=False): # we don't do re, cuz it's already re'ed
        await update.inline_query.answer([]) # idk if this is neccesasry
        return
    greet = get_greeting() +'\n'
    results = list(map(
        lambda t : tg.InlineQueryResultArticle(id=str(uuid4()), title=t, input_message_content=tg.InputTextMessageContent((greet+get_timetable(group, subgroup, t))[:tg.constants.MessageLimit.MAX_TEXT_LENGTH], parse_mode=tg.constants.ParseMode.HTML))
        ,time_prompts
    ))
    await update.inline_query.answer(results)

def main():
    app : ext.Application = ext.ApplicationBuilder().concurrent_updates(True).token(TOKEN).build()
    app.add_handler(ext.CommandHandler("start", start))
    app.add_handler(ext.CommandHandler("help", help))
    app.add_handler(ext.CommandHandler("feedback", feedback))
    app.add_handler(ext.CommandHandler("update", update))
    app.add_handler(ext.CommandHandler("set_update", set_update))
    app.add_handler(ext.CommandHandler("send_personal", send_personal, has_args=1))
    app.add_handler(ext.CommandHandler("send_global", send_global))
    app.add_handler(ext.CommandHandler("getlog", getlog))
    app.add_handler(ext.CommandHandler("makebackups", makebackups, has_args=1))
    app.add_handler(ext.CommandHandler("update_list", update_list))
    app.add_handler(ext.MessageHandler(ext.filters.TEXT, message_handler))
    app.add_handler(ext.MessageHandler(ext.filters.ALL, nontext_message_handler))
    app.add_handler(ext.CallbackQueryHandler(callback_handler))
    app.add_handler(ext.InlineQueryHandler(inline_handler, pattern=r"^\s*\d{2}\-(?:[а-яА-ЯёЁ\-\d]{1,15})(?:\s+\d)?\s*$"))

    app.run_polling(drop_pending_updates=False) # серверная доставалка
    


if __name__ == "__main__":
    logging.log(NOTIFY, "started at "+datetime.now().isoformat())
    main()