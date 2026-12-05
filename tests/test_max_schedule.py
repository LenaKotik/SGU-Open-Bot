import unittest
from datetime import date
from unittest.mock import Mock, call, patch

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

    def test_group_lists_belong_to_individual_lessons(self):
        day = source._parseTimetable(
            schedule(event("Математика", "25-КПКД-1"), event("Физика", "25-КПКД-2"))
        )["2026-12-07"]
        self.assertEqual([entry.groups for entry in day], [["25-КПКД-1"], ["25-КПКД-2"]])
        day[0].groups.append("25-КПКД-3")
        self.assertEqual(day[1].groups, ["25-КПКД-2"])
        self.assertEqual(source.Lesson().groups, [])

    def test_lesson_without_room_or_teacher_is_preserved(self):
        data = event("Онлайн-лекция", "25-КПКД-1", 12)
        data["rooms"] = []
        data["teachers"] = None
        entry, = source._parseTimetable(schedule(data))["2026-12-07"]
        self.assertEqual(entry.subject_name, "Онлайн-лекция")
        self.assertEqual((entry.lector, entry.location, entry.subgroup_id), ("", "", 12))

    def test_paginates_group_directory_until_the_last_page(self):
        first_page = [{"name": f"25-кпкд-{i}", "id": i} for i in range(100)]
        second_page = [{"name": "25-ап-1", "id": 100}]
        with patch.object(source, "_get_list", side_effect=[first_page, second_page]) as request:
            groups = source.getGroupIds()
        self.assertEqual(len(groups), 101)
        self.assertEqual(groups["25-АП-1"], 100)
        self.assertEqual(request.call_args_list, [
            call("institutions/97/groups", {"limit": 100, "offset": 0}),
            call("institutions/97/groups", {"limit": 100, "offset": 100}),
        ])

    def test_http_errors_are_checked_before_decoding(self):
        response = Mock()
        response.raise_for_status.side_effect = source.r.HTTPError("service unavailable")
        with patch.object(source.r, "get", return_value=response) as request, patch.object(
            source, "max_token", "Bearer test"
        ):
            with self.assertRaises(source.r.HTTPError):
                source.getLectors()
        response.json.assert_not_called()
        self.assertEqual(request.call_args.kwargs["headers"], {"Authorization": "Bearer test"})
        self.assertEqual(request.call_args.kwargs["timeout"], (5, 10))

    def test_rejects_non_list_schedule_response(self):
        response = Mock()
        response.json.return_value = {"message": "unexpected response"}
        with patch.object(source.r, "get", return_value=response):
            with self.assertRaisesRegex(ValueError, "ожидался список"):
                source.getTimetable(12, date(2026, 12, 7), date(2026, 12, 7))
