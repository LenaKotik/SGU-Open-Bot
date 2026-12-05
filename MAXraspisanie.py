import re
from datetime import date

import requests as r

from bot_config import max_token
from SGUraspisanie import Lesson, WEEKDAY, WEEKTYPE_ALL, WEEKTYPE_CURRENT, WEEKTYPE_LOWER, WEEKTYPE_UPPER


API_URL = "https://digital-uni-schedule.disp.cloud.vk.team/v1"
INSTITUTION = 97
PAGE_SIZE = 100
TIMEOUT = (5, 10)

_BUILDINGS = {
    414: "ул.Политехническая, 7, ауд",
    413: "ул. Пластунская, 94, ауд",
}
_LESSON_NUMBERS = {
    start: number
    for number, start in enumerate(("08:00", "09:40", "11:20", "13:20", "15:00", "16:40"), 1)
}


def set_max_token(value):
    global max_token
    max_token = value


def _get_list(path, params):
    response = r.get(f"{API_URL}/{path}", params=params, headers={"Authorization": max_token}, timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        raise ValueError(f"{path}: ожидался список")
    return payload


def _parse_lesson(slot, event):
    start = slot["time"]["start"]
    teachers = event.get("teachers") or []
    subgroups = event.get("sub_groups") or []
    rooms = event.get("rooms") or []
    subgroup = re.search(r"\d+$", subgroups[0]["name"]) if subgroups else None
    location = ""
    if rooms:
        room = rooms[0]
        building = room.get("building") or {}
        location = " ".join(filter(None, (_BUILDINGS.get(building.get("id")), room["name"])))

    return Lesson(
        number=_LESSON_NUMBERS[start] if start in _LESSON_NUMBERS else slot["slot_number"],
        time_start=start,
        time_end=slot["time"]["end"],
        subgroup_id=int(subgroup.group()) if subgroup else 0,
        subject_name=event["name"],
        location=location,
        lesson_type=(event.get("type") or {}).get("name", ""),
        lector=teachers[0]["name"] if teachers else "",
        groups=[group["name"] for group in (event.get("groups") or [])],
    )


def _parseTimetable(days):
    result = {}
    for day in days:
        date.fromisoformat(day["date"])
        lessons = []
        for slot in day["slots"]:
            for event in slot["events"]:
                try:
                    lessons.append(_parse_lesson(slot, event))
                except (KeyError, TypeError, AttributeError, ValueError):
                    lessons.append(Lesson(subject_name="Что-то непонятное", lector="Ошибк Ошибкевич",
                                          location="сообщите разрабам"))
        result[day["date"]] = lessons
    return result


def getTimetable(group_id: int, from_: date, to: date) -> dict[str, list[Lesson]]:
    return getBaseTimetable("group", group_id, from_, to)


def getLectorTimetable(lector_id: int, from_: date, to: date) -> dict[str, list[Lesson]]:
    return getBaseTimetable("teacher", lector_id, from_, to)


def getBaseTimetable(entity_type: str, entity_id: int, from_: date, to: date) -> dict[str, list[Lesson]]:
    days = _get_list("schedules", {
        "entity_type": entity_type,
        "entity_id": entity_id,
        "date_from": from_.isoformat(),
        "date_to": to.isoformat(),
    })
    try:
        return _parseTimetable(days)
    except (KeyError, TypeError) as error:
        raise ValueError("schedules: неверная структура расписания") from error


def _get_directory(resource):
    offset = 0
    while True:
        page = _get_list(f"institutions/{INSTITUTION}/{resource}", {"limit": PAGE_SIZE, "offset": offset})
        yield from page
        if len(page) < PAGE_SIZE:
            return
        offset += PAGE_SIZE


def _get_names(resource, *, uppercase=False):
    try:
        return {
            entry["name"].upper() if uppercase else entry["name"]: entry["id"]
            for entry in _get_directory(resource)
        }
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"{resource}: неверная структура справочника") from error


def getGroupIds() -> dict[str, int]:
    return _get_names("groups", uppercase=True)


def getLectors() -> dict[str, int]:
    return _get_names("teachers")
