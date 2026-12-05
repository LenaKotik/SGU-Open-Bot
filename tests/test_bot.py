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

    def test_switching_periods_keeps_week_and_day_in_cache(self):
        fixed = datetime(2026, 12, 9, 12, tzinfo=bot.msc)
        with patch.object(bot, "datetime", wraps=datetime) as clock, patch.object(
            bot.sgu, "getGroupIds", return_value={GROUP: 12}
        ), patch.object(bot.sgu, "getTimetable", return_value={}) as fetch:
            clock.now.return_value = fixed
            bot.get_timetable(GROUP, 0, "Сегодня")
            bot.get_timetable(GROUP, 0, "Вся неделя")
            bot.get_timetable(GROUP, 0, "Сегодня")
            bot.get_timetable(GROUP, 0, "Вся неделя")
        self.assertEqual(fetch.call_count, 2)

    def test_archive_covers_dates_omitted_by_source_and_expires(self):
        def at(day):
            return datetime(2026, 12, day, 12, tzinfo=bot.msc)

        with patch.object(bot, "datetime", wraps=datetime) as clock, patch.object(
            bot.sgu, "getGroupIds", return_value={GROUP: 12}
        ), patch.object(bot.sgu, "getTimetable", return_value={}) as fetch:
            clock.now.return_value = at(12)
            bot.get_timetable(GROUP, 0, "Вся след. неделя")
            fetch.side_effect = bot.sgu.r.ConnectionError("offline")
            clock.now.return_value = at(14)
            archived = bot.get_timetable(GROUP, 0, "Сегодня")
            self.assertIn("Достаю расписание из архива", archived)
            self.assertIn("пар нет", archived)
            clock.now.return_value = at(19)
            self.assertIn("не удалось", bot.get_timetable(GROUP, 0, "Сегодня"))
        self.assertEqual(fetch.call_count, 3)

    def test_reports_no_lessons_after_subgroup_filtering(self):
        today = datetime.now(bot.msc).date()
        with patch.object(bot.sgu, "getGroupIds", return_value={GROUP: 12}), patch.object(
            bot.sgu, "getTimetable", return_value={today.isoformat(): [lesson("Практика", 1)]}
        ):
            result = bot.get_timetable(GROUP, 2, "Сегодня")
        self.assertIn("пар нет", result)
        self.assertNotIn("Практика", result)

    def test_escapes_lesson_fields_and_labels_other_subgroups(self):
        entry = lesson("А & Б <В>\n\nЛекция", 12)
        entry.lector = "Сидоров <старший>"
        entry.groups = ["А&Б"]
        result = bot.display_lesson(entry, show_groups=True)
        self.assertIn("<b>А &amp; Б &lt;В&gt; Лекция(А&amp;Б)</b>", result)
        self.assertIn("Сидоров &lt;старший&gt;", result)
        self.assertIn("[Подгруппа 12]", result)

    def test_splits_long_timetable_at_complete_lesson_boundaries(self):
        blocks = [f"<b>{str(index) * 2000}</b>" for index in range(5)]
        chunks, parse_mode = bot.split_timetable_message("\n\n".join(blocks))
        self.assertEqual(parse_mode, bot.tg.constants.ParseMode.HTML)
        self.assertEqual("\n\n".join(chunks).split("\n\n"), blocks)
        self.assertTrue(all(len(chunk) <= 4096 for chunk in chunks))
        self.assertTrue(all(chunk.startswith("<b>") and chunk.endswith("</b>") for chunk in chunks))

    def test_overlong_lesson_is_returned_as_split_plain_text(self):
        subject = "<" * 5000
        formatted = bot.display_lesson(lesson(subject))
        chunks, parse_mode = bot.split_timetable_message(formatted)
        self.assertIsNone(parse_mode)
        self.assertIn(subject, "".join(chunks))
        self.assertTrue(all(len(chunk) <= 4096 for chunk in chunks))

    def test_group_and_teacher_ids_use_separate_cache_entries(self):
        today = datetime.now(bot.msc).date()
        groups = {today.isoformat(): [lesson("Практика")]}
        teachers = {today.isoformat(): [lesson("Лекция")]}
        with patch.object(bot.sgu, "getGroupIds", return_value={"42": 42}), patch.object(
            bot.sgu, "getTimetable", return_value=groups
        ) as group_request, patch.object(bot.sgu, "getLectorTimetable", return_value=teachers) as teacher_request:
            self.assertEqual(bot.get_full_timetable("42", today, today), (groups, False))
            self.assertEqual(bot.get_full_timetable("42", today, today, is_lector=True), (teachers, False))
        group_request.assert_called_once_with(42, today, today)
        teacher_request.assert_called_once_with(42, today, today)

    def test_backup_counts_only_fresh_downloads(self):
        with patch.object(bot.sgu, "getGroupIds", return_value={GROUP: 12, "25-КПКД-2": 13}), patch.object(
            bot.sgu, "getLectors", return_value={"Иванов": 42}
        ), patch.object(bot.sgu, "getTimetable", side_effect=[{}, bot.sgu.r.HTTPError("offline")]) as groups, patch.object(
            bot.sgu, "getLectorTimetable", return_value={}
        ) as teachers:
            self.assertEqual(bot.make_backups(), 2)
        _, start, end = groups.call_args_list[0].args
        self.assertEqual((start.weekday(), end.weekday(), (end - start).days), (0, 6, 13))
        teachers.assert_called_once_with(42, start, end)


class StartupTests(unittest.TestCase):
    def test_builds_and_registers_bot_without_contacting_telegram(self):
        with patch.multiple(bot, TOKEN="123456:offline-test", max_token="test"), patch.object(
            bot.ext.Application, "run_polling", autospec=True
        ) as poll:
            bot.main()
        app = poll.call_args.args[0]
        self.assertIn("start", app.handlers[0][0].commands)
        backups = next(handler for handler in app.handlers[0] if "makebackups" in getattr(handler, "commands", ()))
        self.assertEqual(backups.has_args, 0)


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
        start_markup = self.user.send_message.await_args_list[1].kwargs["reply_markup"]
        self.assertEqual([[button.callback_data for button in row] for row in start_markup.inline_keyboard],
                         [["melector"]])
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

    async def test_first_favourite_creates_storage(self):
        with TemporaryDirectory() as directory, chdir(directory):
            bot.user_groups[self.user.id] = GROUP
            query = SimpleNamespace(data="save", from_user=self.user, answer=AsyncMock())
            await bot.callback_handler(SimpleNamespace(callback_query=query), None)
            query.answer.assert_awaited_once_with("Группа сохранена!")
            bot._favourites_cache = None
            self.assertEqual(bot.get_favourites(), {123: [GROUP]})

    async def test_failed_replace_keeps_previous_favourites_and_allows_retry(self):
        with TemporaryDirectory() as directory, chdir(directory):
            Path("data").mkdir()
            path = Path("data/favourites.json")
            original = '{"456": ["24-КПКД-1"]}'
            path.write_text(original, encoding="utf-8")
            bot.user_groups[self.user.id] = GROUP
            query = SimpleNamespace(data="save", from_user=self.user, answer=AsyncMock())
            request = SimpleNamespace(callback_query=query)
            with patch.object(Path, "replace", side_effect=PermissionError):
                await bot.callback_handler(request, None)
            query.answer.assert_awaited_once_with("Не удалось сохранить группу")
            self.assertEqual(bot.get_favourites(), {456: ["24-КПКД-1"]})
            self.assertEqual(path.read_text(encoding="utf-8"), original)
            self.assertEqual(list(path.parent.iterdir()), [path])
            await bot.callback_handler(request, None)
            self.assertEqual(bot.get_favourites(), {456: ["24-КПКД-1"], 123: [GROUP]})

    async def test_inline_rejects_subgroup_outside_supported_range(self):
        query = SimpleNamespace(query=f"{GROUP} 9", answer=AsyncMock())
        with patch.object(bot.sgu, "getGroupIds") as fetch:
            await bot.inline_handler(SimpleNamespace(effective_user=self.user, inline_query=query), None)
        query.answer.assert_awaited_once_with([])
        fetch.assert_not_called()

    async def test_teacher_search_matches_input_literally(self):
        message = SimpleNamespace(text=" [ё] ", reply_text=AsyncMock())
        with patch.object(bot.sgu, "getLectors", return_value={"Иванов [Ё]": 42, "Петров": 13}):
            await bot.state_lector_handler(message)
        keyboard = message.reply_text.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual([row[0].callback_data for row in keyboard], ["lec:42"])
