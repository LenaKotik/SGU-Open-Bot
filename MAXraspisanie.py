#from MaxBridge import MaxAPI
#from bot_config import MAX_TOKEN
from SGUraspisanie import Lesson, WEEKDAY, WEEKTYPE_ALL, WEEKTYPE_CURRENT, WEEKTYPE_LOWER, WEEKTYPE_UPPER
from datetime import date, timedelta, datetime, timezone
import json
import time
from bot_config import max_token

import requests as r

def set_max_token(v):
    global max_token
    max_token = v

def _parseGroups(grs1, grs2):
    res = {}
    for g in grs1:
        res[g['name'].upper()] = g['id']
    for g in grs2:
        res[g['name'].upper()] = g['id']
    return res

_building = {
    414 : "ул.Политехническая, 7, ауд",
    413 : "ул. Пластунская, 94, ауд"
             }
def _get_building(bn):
    if bn in _building:
        return _building[bn]
    return ""

_lesson_number = [
    "08:00",
    "09:40",
    "11:20",
    "13:20",
    "15:00",
    "16:40"
]

def _parseTimetable(tt):
    res = {}
    for day in tt:
        lessons = []
        for s in day["slots"]:
            for l in s["events"]:
                les = Lesson()
                for g in l["groups"]: # don't assume 1 group
                    les.groups.append(g["name"])
                try:
                    if s["time"]["start"] in _lesson_number:
                        les.number = _lesson_number.index(s["time"]["start"])+1
                    else:
                        les.number = s["slot_number"]
                    les.lesson_type = l["type"]["name"]
                    les.subject_name = l["name"]
                    les.lector = l["teachers"][0]["name"] # assume 1 teacher
                    les.groups = []
                    if l["sub_groups"] == []:
                        les.subgroup_id = 0
                    else:
                        sub = l["sub_groups"][0]["name"][-1] # assume 1 group
                        if sub.isdigit():
                            les.subgroup_id = int(sub)
                    if l['rooms'][0]['building'] == None:
                        les.location = l['rooms'][0]["name"]
                    else:
                        les.location = f"{_get_building(l['rooms'][0]['building']['id'])} {l['rooms'][0]['name']}" # assume 1 room
                    les.time_start= s["time"]["start"]
                    les.time_end =  s["time"]["end"]
                except:
                    les.subject_name = "Что-то непонятное"
                    les.lector = "Ошибк Ошибкевич"
                    les.number=0
                    les.location = "сообщите разрабам"
                lessons.append(les)
        #lessons2 = []
        #def has_lesson(l : Lesson, ls : list[Lesson]):
        #    for i in range(len(ls)):
        #        if ((l.subject_name) == (ls[i].subject_name)) and ((l.time_start) == (ls[i].time_start)) and ((l.subgroup_id) == (ls[i].subgroup_id)):
        #            return i
        #    return -1

        #for les in lessons:
        #    les_i = has_lesson(les, lessons2)
        #    if les_i != -1:
        #        for g in les.groups:
        #            lessons2[les_i].groups.append(g)
        #    else:
        #        lessons2.append(les)
                
        res[day["date"]] = lessons
    #print(list(res.keys()))
    return res

def getTimetable(group_id: int,from_ : date, to : date) -> dict[str, list[Lesson]]:
    return getBaseTimetable("group", group_id, from_, to)

def getLectorTimetable(lector_id : int,from_ : date, to : date) -> dict[str, list[Lesson]]:
    return getBaseTimetable("teacher", lector_id, from_, to)

def getBaseTimetable(entity_type : str, entity_id: int,from_ : date, to : date) -> dict[str, list[Lesson]]:
    global max_token
    addr = f"https://digital-uni-schedule.disp.cloud.vk.team/v1/schedules?entity_type={entity_type}&entity_id={entity_id}&date_to={to.isoformat()}&date_from={from_.isoformat()}"
    resp = r.get(addr, headers={"Authorization":max_token}, timeout=(5, 10))
    jd = json.decoder.JSONDecoder()
    return _parseTimetable(jd.decode(resp.text))

def getGroupIds():
    global max_token
    addr1 = "https://digital-uni-schedule.disp.cloud.vk.team/v1/institutions/97/groups?limit=100&offset=0"
    addr2 = "https://digital-uni-schedule.disp.cloud.vk.team/v1/institutions/97/groups?limit=100&offset=100"
    resp1 = r.get(addr1, headers={"Authorization":max_token})
    resp2 = r.get(addr2, headers={"Authorization":max_token})
    print(resp1.text)
    jd = json.decoder.JSONDecoder()
    return _parseGroups(jd.decode(resp1.text), jd.decode(resp2.text))

def _parseLectors(llist):
    res = {}
    jd = json.decoder.JSONDecoder()
    for lchunk in llist:
        for l in jd.decode(lchunk):
            res[l["name"]] = l["id"]
    return res

def getLectors():
    global max_token
    resps = []
    for i in range(4): # too lazy to automate rn
        addr = f"https://digital-uni-schedule.disp.cloud.vk.team/v1/institutions/97/teachers?limit=100&offset={i}00"
        resp = r.get(addr, headers={"Authorization":max_token})
        resps.append(resp.text)
    return _parseLectors(resps)

if __name__ == '__main__':
    res = r.post("https://digital-uni-schedule.disp.cloud.vk.team/v1/auth", headers={"X-Max":max_token})
    print(res.text)