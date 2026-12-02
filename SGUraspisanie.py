import requests
import re
#from datetime import datetime

WEEKTYPE_ALL, WEEKTYPE_UPPER, WEEKTYPE_LOWER, WEEKTYPE_CURRENT = (0,1,2,3)
WEEKDAY = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресение"]

class Lesson:
    number : int = 0
    time_start : str = "00:00" #TODO: сделать из этого реальное время
    time_end : str = "00:00"
    weektype : int = WEEKTYPE_ALL # тип недели, один из двух
    subgroup_id : int = 0 # Подгруппа для которой пара, или '0' если пара для всех
    subject_name : str = "" # полное название предмета (вместе с потоком)
    location : str = "" # где будет пара #TODO: Разделить название корпуса и номер аудитории, по приколу хз
    lesson_type : str = ""
    lector : str = "" # преподаватель (должность, фамилия, инициалы)
    groups : list[str] = [] # группа(ы)
    def __str__(self):
        return f"{self.number} пара ---------- {self.subject_name}({','.join(self.groups)})\n{self.time_start}-{self.time_end}  ---------- {self.lesson_type} - {self.lector}\n{self.location}"

def delete24STOGI(): # Удаляет 24-СТОГИ с сайта, использовать осторожно
    resp = requests.post("http://timetable.sutr.ru/api/groups", params="act=rm&gid=982") # Удалить 24-СТОГИ
    return resp.content

def _innerSlice(string:str,start_tag:str,end_tag:str)->str:
    return string[string.find(start_tag)+len(start_tag):string.find(end_tag)] # if find returns -1 my balls will explode

def _parseTimetable(code: str) -> dict[str, list[Lesson]]: # Возвращает словарь с соответствием названий дней недели и списка объекта пар на это день
    blocks = _innerSlice(code, '</button></div></form></details></div></span>', '</main><footer>').split('<div class="table-field tile shadow"><table class="timetable"><caption class="weekday">')
    result = {}
    for b in blocks[1:]:
        cut = b.split('</caption><thead><tr><th class="number-of-lesson">№ пары</th><th class="subject">Предмет</th></tr></thead><tbody>')
        lesson_data = re.split(r"<tr class=\"lesson subgrouping\" data-pair-id=\"(?:\d+)\"><td class=\"number\"><ul class=\"list\"><li class=\"table-row-heading\">(\d) пара</li><li>(\d{1,2}:\d{2})-(\d{1,2}:\d{2})</li>(?:<li class=\"note\"><a class=\"note\" href=\"/timetable\?group=(?:\d+)&filter=1&weektype=\d\">((?:Верхняя)|(?:Нижняя)) неделя</a></li>)?</ul></td><td class=\"name\">\s*<ul class=\"list\" (?:data-subgroup=\"(\d)\")?><li class=\"table-row-heading\">(.+)</li>\s*<li style=\"font-size: 14px;\">(.+)</li><li style=\"color: #636363;font-size: 14px;\">(.+) - (.+)\s*</li>\s*</ul></td></tr>", # Pohui
                    cut[1]
                 )
        lessons = []
        for i in range(10, len(lesson_data), 10): 
            l = Lesson()
            l.number = lesson_data[i-9]
            l.time_start = lesson_data[i-8]
            l.time_end = lesson_data[i-7]
            l.weektype = WEEKTYPE_ALL if lesson_data[i-6]==None else (WEEKTYPE_UPPER if lesson_data[i-6]=="Верхняя" else WEEKTYPE_LOWER)
            l.subgroup_id = int(lesson_data[i-5]) if (lesson_data[i-5] and lesson_data[i-5].isdigit()) else 0
            l.subject_name = lesson_data[i-4]
            l.location = lesson_data[i-3]
            l.lesson_type = lesson_data[i-2]
            l.lector = lesson_data[i-1]
            lessons.append(l)
        result[cut[0]]= lessons
    return result

def _parseGroups(code : str) -> dict[str,int]:
    blocks = _innerSlice(code, '<select name="group_id">', '</option></select>').split('</option><option')
    result = {}
    for b in blocks[1:]:
        m =re.fullmatch(r" value=\"(\d+)\">(.+)", b)
        if m:
            result[m.group(2).upper()] = int(m.group(1)) # changed !!!
    return result


def getTimetable(group_id: int, subgroup_id: int = 0, weektype: int = WEEKTYPE_ALL): # Основная функция (см. parseTimetable) #TODO: Тип возврата
    address = f"http://timetable.sutr.ru/timetable?filter=1&group={group_id}&weektype={'cur' if weektype == WEEKTYPE_CURRENT else weektype}&subgroup={subgroup_id}" #TODO: Weektype
    cs = requests.cookies.cookiejar_from_dict({"lector":"1", "path" : "/", "domain" : "timetable.sutr.ru"}) # 🤐 мега трюк
    sesh = requests.sessions.Session()
    sesh.cookies = cs
    response = sesh.get(address, allow_redirects=False)
    sesh.close()
    return _parseTimetable(response.text)

def getGroupIds() -> dict[str,int]:
    address = "http://timetable.sutr.ru/studentSetup"
    sesh = requests.sessions.Session()
    response = sesh.get(address, allow_redirects=False)
    sesh.close()
    return _parseGroups(response.text)

def getCurrentWeektype() -> int:
    address = "http://timetable.sutr.ru/"
    sesh = requests.sessions.Session()
    response = sesh.get(address, allow_redirects=False)
    sesh.close()
    return WEEKTYPE_LOWER if (response.text.find("Нижняя неделя") != -1) else WEEKTYPE_UPPER