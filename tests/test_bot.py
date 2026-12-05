import unittest
from contextlib import chdir
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import SGUbot as bot


GROUP = "25-КПКД-1"


def lesson(subject, subgroup=0):
    entry = bot.sgu.Lesson()
    entry.number = 1
    entry.time_start = "08:00"
    entry.time_end = "09:30"
    entry.subject_name = subject
    entry.subgroup_id = subgroup
    entry.groups = [GROUP]
    return entry


class TimetableTests(unittest.TestCase):
    def setUp(self):
        bot.drop_cache()
        self.addCleanup(bot.drop_cache)

    def test_intervals_use_moscow_calendar_and_include_sunday(self):
        group = GROUP
        cases = {
            "Сегодня": (date(2026, 12, 6), date(2026, 12, 6)),
            "Завтра": (date(2026, 12, 7), date(2026, 12, 7)),
            "Вся неделя": (date(2026, 11, 30), date(2026, 12, 6)),
            "Вся след. неделя": (date(2026, 12, 7), date(2026, 12, 13)),
        }
        with patch.object(bot, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 6, 0, 30, tzinfo=bot.msc)
            for interval, (start, end) in cases.items():
                with self.subTest(interval=interval), patch.object(
                    bot.sgu, "getTimetable", return_value={start.isoformat(): []}
                ) as fetch, patch.object(bot.sgu, "getGroupIds", return_value={group: 12}):
                    bot.drop_cache()
                    bot.get_timetable(group, 0, interval, force=True)
                    fetch.assert_called_once_with(12, start, end)

    def test_renders_only_common_lessons_and_selected_subgroup(self):
        today = datetime.now(bot.msc).date()
        schedule = {today.isoformat(): [lesson("Общая"), lesson("Первая", 1), lesson("Вторая", 2)]}
        with patch.object(bot.sgu, "getGroupIds", return_value={GROUP: 12}), patch.object(
            bot.sgu, "getTimetable", return_value=schedule
        ):
            result = bot.get_timetable(GROUP, 2, "Сегодня")
        self.assertIn(f"<b>{GROUP}</b>", result)
        self.assertIn("<b>Общая</b>", result)
        self.assertIn("<b>Вторая</b>", result)
        self.assertNotIn("<b>Первая</b>", result)

    def test_teacher_timetable_includes_group_names(self):
        today = datetime.now(bot.msc).date()
        with patch.object(
            bot.sgu, "getLectorTimetable", return_value={today.isoformat(): [lesson("Лекция")]}
        ) as fetch:
            result = bot.get_timetable("42", 0, "Сегодня", is_lector=True)
        fetch.assert_called_once_with(42, today, today)
        self.assertIn(f"<b>Лекция({GROUP})</b>", result)

    def test_reuses_schedule_and_falls_back_to_archive(self):
        today = datetime.now(bot.msc).date()
        day = today.isoformat()
        with patch.object(bot.sgu, "getGroupIds", return_value={GROUP: 12}), patch.object(
            bot.sgu, "getTimetable", return_value={day: [lesson("Лекция")]}
        ) as fetch:
            first = bot.get_timetable(GROUP, 0, "Сегодня")
            self.assertEqual(bot.get_timetable(GROUP, 0, "Сегодня"), first)
            fetch.assert_called_once()
            fetch.side_effect = bot.sgu.r.ConnectionError("offline")
            archived = bot.get_timetable(GROUP, 0, "Сегодня", force=True)
        self.assertIn("Достаю расписание из архива", archived)
        self.assertIn("<b>Лекция</b>", archived)


class HandlerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for state in (bot.user_states, bot.user_groups, bot.user_subgroups, bot.user_lector, bot.user_force):
            state.clear()
            self.addCleanup(state.clear)
        bot.user_cache.clear()
        self.addCleanup(bot.user_cache.clear)
        bot.drop_cache()
        self.addCleanup(bot.drop_cache)
        self.user = SimpleNamespace(id=123, username="student", send_message=AsyncMock())
        self.enterContext(patch.object(bot, "_favourites_cache", None))

    async def test_student_selects_group_subgroup_and_day(self):
        today = datetime.now(bot.msc).date()
        with patch.object(bot.sgu, "getGroupIds", return_value={GROUP: 12}), patch.object(
            bot.sgu, "getTimetable", return_value={today.isoformat(): [lesson("Лекция")]}
        ) as fetch, patch.object(bot, "get_favourites", return_value=None):
            await bot.start(SimpleNamespace(effective_user=self.user), None)
            for text in (GROUP.lower(), "(2) Вторая", "Сегодня"):
                message = SimpleNamespace(text=text, from_user=self.user, reply_text=AsyncMock())
                await bot.message_handler(SimpleNamespace(message=message), None)
        fetch.assert_called_once_with(12, today, today)
        self.assertIn("<b>Лекция</b>", message.reply_text.await_args.args[0])
        buttons = message.reply_text.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual([row[0].callback_data for row in buttons], ["menu", "save"])

    async def test_inline_query_offers_four_periods(self):
        query = SimpleNamespace(query=f"{GROUP.lower()} 2", answer=AsyncMock())
        with patch.object(bot.sgu, "getGroupIds", return_value={GROUP: 12}), patch.object(
            bot, "get_timetable", return_value="Расписание"
        ) as timetable:
            await bot.inline_handler(SimpleNamespace(effective_user=self.user, inline_query=query), None)
        articles = query.answer.await_args.args[0]
        self.assertEqual([article.title for article in articles], bot.time_prompts)
        self.assertEqual([call.args[:2] for call in timetable.call_args_list], [(GROUP, 2)] * 4)

    async def test_save_keeps_existing_favourites_file_format(self):
        with TemporaryDirectory() as directory, chdir(directory):
            Path("data").mkdir()
            path = Path("data/favourites.json")
            path.write_text('{"456": ["24-КПКД-1"]}', encoding="utf-8")
            bot.user_groups[self.user.id] = GROUP
            query = SimpleNamespace(data="save", from_user=self.user, answer=AsyncMock())
            await bot.callback_handler(SimpleNamespace(callback_query=query), None)
            query.answer.assert_awaited_once_with("Группа сохранена!")
            bot._favourites_cache = None
            self.assertEqual(bot.get_favourites(), {456: ["24-КПКД-1"], 123: [GROUP]})
