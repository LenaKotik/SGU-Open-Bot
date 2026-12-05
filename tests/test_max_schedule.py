import unittest
from datetime import date
from unittest.mock import patch

import MAXraspisanie as source


def event(name, group, subgroup=None):
    return {
        "name": name,
        "type": {"name": "Практика"},
        "teachers": [{"name": "Иванов И. И."}],
        "groups": [{"name": group}],
        "sub_groups": [{"name": f"Подгруппа {subgroup}"}] if subgroup else [],
        "rooms": [{"name": "203", "building": {"id": 413}}],
    }


def schedule(*events):
    return [
        {
            "date": "2026-12-07",
            "slots": [
                {"slot_number": 5, "time": {"start": "09:40", "end": "11:10"}, "events": list(events)}
            ],
        },
        {"date": "2026-12-08", "slots": []},
    ]


class MaxScheduleTests(unittest.TestCase):
    def test_parses_times_subgroup_and_room_and_keeps_days_without_lessons(self):
        result = source._parseTimetable(schedule(event("Математика", "25-КПКД-1", 2)))
        self.assertEqual(result["2026-12-08"], [])
        entry, = result["2026-12-07"]
        self.assertEqual((entry.number, entry.time_start, entry.time_end), (2, "09:40", "11:10"))
        self.assertEqual((entry.subject_name, entry.lesson_type), ("Математика", "Практика"))
        self.assertEqual((entry.lector, entry.subgroup_id), ("Иванов И. И.", 2))
        self.assertEqual(entry.location, "ул. Пластунская, 94, ауд 203")

    def test_group_and_teacher_requests_use_the_same_date_range(self):
        start, end = date(2026, 12, 7), date(2026, 12, 8)
        with patch.object(source, "getBaseTimetable", return_value={}) as fetch:
            self.assertEqual(source.getTimetable(12, start, end), {})
            fetch.assert_called_once_with("group", 12, start, end)
            fetch.reset_mock()
            self.assertEqual(source.getLectorTimetable(42, start, end), {})
            fetch.assert_called_once_with("teacher", 42, start, end)
