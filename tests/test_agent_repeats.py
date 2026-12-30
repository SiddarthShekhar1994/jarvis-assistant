"""The no-repeat guard (agent.repeats): what is the same call, what is news, when a task is told and when it is stopped,
and whole runs in which a fake engine loops. Every value is invented; no network, no real Claude Code."""

from __future__ import annotations

import itertools
import threading
import unittest
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest import mock

from briefing_reader.agent import drive, repeats, tools
from briefing_reader.agent import runner as ar
from briefing_reader.agent.firewall import WebFirewall
from briefing_reader.agent.repeats import GO, HOLD, STOP, TELL, RepeatGuard, call_key
from briefing_reader.agent.tools import RunContext, ToolResult
from tests import agent_fakes
from tests.agent_fakes import FakeControl, FakeDriveBrowser, FakeEngine, FakePage
from tests.test_agent_drive import FORM_URL, TIMING, DriveCase, form_page, pages
from tests.test_agent_run import RunCase

setUpModule = agent_fakes.take_done_at_its_word          # (these scripts end with "done" to test the loop, not the report)
BY_NAME = {tool.name: tool for tool in (*tools.TOOLS, *tools.DRIVE_TOOLS)}
PAGE = "https://www.example.org/list"


def page_text(words: str) -> str:
    return tools.untrusted("a web page", words)


class GuardCase(unittest.TestCase):
    def setUp(self) -> None:
        self.guard = RepeatGuard()
        self.context = RunContext(run_id="r1", web=SimpleNamespace(
            book=SimpleNamespace(address=lambda number: {1: PAGE, 2: "https://www.example.org/two"}.get(number, ""))))

    def do(self, tool: str, text: str | ToolResult = "", /, **args: Any) -> str:
        """One call and what it came to; the guard's word on it. A change it holds is not made."""
        key, verdict = self.guard.before(BY_NAME[tool], args, self.context)
        if verdict:
            return verdict
        result = text if isinstance(text, ToolResult) else ToolResult(text)
        return self.guard.after(key, BY_NAME[tool], result, self.context)

    def many(self, count: int, tool: str, text: str | ToolResult = "", /, **args: Any) -> list[str]:
        return [self.do(tool, text, **args) for _ in range(count)]

    def same(self, tool: str, one: dict[str, Any], other: dict[str, Any]) -> bool:
        return call_key(BY_NAME[tool], one, self.context) == call_key(BY_NAME[tool], other, self.context)


class SameCallTests(GuardCase):
    def test_spaces_capitals_order_and_unseen_letters_hide_nothing(self) -> None:
        self.assertTrue(self.same("web_search", {"query": "quiet laptops"}, {"query": "  Laptops\u200b   QUIET "}))
        self.assertTrue(self.same("mail_search", {"words": "from:sam budget"}, {"words": "Budget  from:Sam"}))
        self.assertTrue(self.same("open_page", {"url": PAGE}, {"number": 1}))
        self.assertTrue(self.same("open_page", {"url": PAGE}, {"url": PAGE + "#part"}))
        self.assertTrue(self.same("calendar_find", {"from": "2026-11-05", "to": "2026-11-08"},
                                  {"to": "2026-11-08", "from": "2026-11-05"}))

    def test_a_spoken_line_is_no_part_of_the_call(self) -> None:
        self.assertTrue(self.same("open_page", {"url": PAGE, "line": "Opening it."}, {"url": PAGE, "line": "Once more."}))

    def test_what_really_differs_is_another_call(self) -> None:
        self.assertFalse(self.same("web_search", {"query": "quiet laptops"}, {"query": "quiet laptops 2026"}))
        self.assertFalse(self.same("open_page", {"number": 1}, {"number": 2}))
        self.assertTrue(self.same("open_thing", {"ref": "f1"}, {"ref": "f1", "show_in_folder": False}))
        self.assertFalse(self.same("write_file", {"name": "a.yml", "text": "a:\n  b: 1"},
                                   {"name": "a.yml", "text": "a:\nb: 1"}))

    def test_input_that_is_no_object_is_still_a_call(self) -> None:
        self.assertEqual(self.guard.before(BY_NAME["web_search"], ["x"], self.context)[1], GO)

    def test_its_repr_and_keys_hold_no_words(self) -> None:
        self.do("web_search", "secret words", query="Okonkwo salary")
        self.assertNotIn("okonkwo", (repr(self.guard) + repr(self.guard._had) + repr(self.guard._changes)).casefold())


class ReadingTests(GuardCase):
    def test_one_call_over_and_over(self) -> None:
        self.assertEqual(self.many(5, "web_search", "the same list", query="quiet laptops"), [GO, GO, TELL, GO, STOP])

    def test_arguments_that_differ_only_in_how_they_are_written(self) -> None:
        said = [self.do("web_search", "the same list", query=query) for query in
                ("quiet laptops", "Quiet  laptops", "laptops quiet", " QUIET LAPTOPS ", "laptops\u200b quiet")]
        self.assertEqual(said, [GO, GO, TELL, GO, STOP])

    def test_a_new_random_mark_round_the_page_is_no_news(self) -> None:
        said = [self.do("open_page", page_text("Same page."), url=PAGE) for _ in range(5)]
        self.assertEqual(said, [GO, GO, TELL, GO, STOP])

    def loop(self, *names: str) -> list[str]:
        turns = itertools.cycle(names)
        said: list[str] = []
        while STOP not in said and len(said) < 60:
            query = next(turns)
            said.append(self.do("web_search", f"results of {query}", query=query))
        return said

    def test_two_calls_in_turn_and_a_loop_of_three_and_of_seven(self) -> None:
        for size in (2, 3, 7):
            with self.subTest(size=size):
                self.guard = RepeatGuard()
                said = self.loop(*(f"word{number}" for number in range(size)))
                self.assertEqual(said.count(TELL), 1)
                self.assertEqual(said.index(TELL), 2 * size)      # the third time round
                self.assertEqual((said[-1], len(said)), (STOP, 4 * size + 1))

    def test_plans_and_spoken_lines_between_hide_nothing(self) -> None:
        said = []
        for number in range(5):
            said.append(self.do("web_search", "the same list", query="quiet laptops"))
            self.do("update_plan", f"plan {number}", found=f"{number}", steps=[{"text": f"step {number}", "status": "doing"}])
            self.do("say", f"said {number}", text=f"Trying again, {number}.")
        self.assertEqual(said, [GO, GO, TELL, GO, STOP])

    def test_reading_on_never_trips_it(self) -> None:
        said = [self.do("read_more", page_text(f"Part {number}")) for number in range(30)]
        self.assertEqual(set(said), {GO})

    def test_a_page_that_changes_a_little_each_time_is_news(self) -> None:
        said = [self.do("look_at_page", page_text(f"Build running: {number}% done")) for number in range(30)]
        self.assertEqual(set(said), {GO})

    def test_back_to_the_results_between_pages_is_fine(self) -> None:
        said = []
        for number in range(12):
            said.append(self.do("web_search", "the same list", query="quiet laptops"))
            said.append(self.do("open_page", page_text(f"Laptop {number}"), url=f"{PAGE}/{number}"))
        self.assertEqual(set(said), {GO})

    def test_a_page_still_loading_gets_longer(self) -> None:
        loading = ToolResult(page_text("Please wait"), fields=(("Still loading", "yes"),))
        said = self.many(9, "look_at_page", loading)
        self.assertEqual((said.index(TELL), said.index(STOP)), (6, 8))

    def test_another_loop_after_the_first_ends_sooner(self) -> None:
        for number in range(2):
            self.assertEqual(self.many(3, "web_search", f"list {number}", query=f"word{number}"), [GO, GO, TELL])
        self.assertEqual(self.many(3, "web_search", "list 9", query="word9"), [GO, GO, STOP])

    def test_bad_input_is_one_mistake_however_it_is_dressed(self) -> None:
        said = [self.do("web_search", tools.error("query is missing", tools.BAD_INPUT), queri=f"laptops {number}")
                for number in range(5)]
        self.assertEqual(said, [GO, GO, TELL, GO, STOP])

    def test_a_refusal_that_counts_seconds_is_the_same_refusal(self) -> None:
        said = [self.do("web_search", tools.error(f"Too fast: wait {number} s", tools.RATE), query="laptops")
                for number in range(9, 4, -1)]
        self.assertEqual(said, [GO, GO, TELL, GO, STOP])

    def test_a_report_refused_over_and_over(self) -> None:
        said = [self.do("finish", tools.error("1 of those outputs is not a file."), summary=f"Done {number}", outcome="done")
                for number in range(5)]
        self.assertNotIn(STOP, said[:4])
        self.assertEqual(self.many(5, "finish", tools.error("not a file"), summary="Done", outcome="done"),
                         [GO, GO, TELL, GO, STOP])

    def test_the_owner_s_word_starts_it_again(self) -> None:
        self.many(4, "web_search", "the same list", query="quiet laptops")
        self.guard.owner_spoke()
        self.assertEqual(self.many(2, "web_search", "the same list", query="quiet laptops"), [GO, GO])


class ChangingTests(GuardCase):
    def test_one_click_over_and_over_is_not_made_a_third_time(self) -> None:
        self.assertEqual(self.many(4, "click", "Clicked.", ref="e7"), [GO, GO, HOLD, STOP])

    def test_what_is_read_elsewhere_clears_nothing(self) -> None:
        said = []
        for number in range(4):
            said.append(self.do("click", "Clicked.", ref="e7"))
            self.do("web_search", f"list {number}", query=f"word{number}")
        self.assertEqual(said, [GO, GO, HOLD, STOP])

    def click_and_look(self, words: Any, times: int = 12) -> list[str]:
        said = []
        for number in range(times):
            said.append(self.do("click", "Clicked.", ref="e7"))
            self.do("look_at_page", page_text(words(number)))
            if said[-1] == STOP:
                break
        return said

    def test_a_page_with_only_a_clock_or_a_counter_moving(self) -> None:
        for words in (lambda n: f"Continue 12:00:{n:02d}", lambda n: f"Your basket has {n} things. Continue"):
            with self.subTest(words=words(0)):
                self.guard = RepeatGuard()
                said = self.click_and_look(words)
                self.assertLessEqual(said.count(GO), repeats.CHANGED_LIMIT + 1)
                self.assertEqual(said[-2:], [HOLD, STOP])

    def test_a_dead_button_on_a_page_that_never_changes(self) -> None:
        self.assertEqual(self.click_and_look(lambda _n: "Continue"), [GO, GO, HOLD, STOP])

    def test_next_through_pages_that_are_really_new(self) -> None:
        words = ("amber brook cedar", "delta ember fjord", "grove heron inlet", "jetty kelp lagoon", "marsh nectar otter",
                 "pebble quarry ridge", "summit tundra umber", "valley willow yarrow")
        self.assertEqual(set(self.click_and_look(lambda n: words[n], len(words))), {GO})

    def test_a_number_stepper(self) -> None:
        self.assertEqual(set(self.click_and_look(lambda n: f"Quantity {n}", 4)), {GO})

    def test_a_task_that_looks_when_told_goes_on(self) -> None:
        self.assertEqual(self.many(3, "click", "Clicked.", ref="e7"), [GO, GO, HOLD])
        self.do("look_at_page", page_text("Add Delete"))        # its first look: nothing to hold it against
        self.assertEqual(self.many(3, "click", "Clicked.", ref="e7"), [GO, GO, HOLD])
        self.do("look_at_page", page_text("Add Delete"))        # and nothing came of those two
        self.assertEqual(self.do("click", "Clicked.", ref="e7"), STOP)

    def test_twice_between_looks_and_five_in_all(self) -> None:
        self.do("list_controls", page_text("Add Delete"))
        said = []
        for number in range(3):
            said += [self.do("click", "Clicked.", ref="e7") for _ in range(2)]
            self.do("list_controls", page_text("Add Delete" + " Delete" * (number + 1) * 2))
        self.assertEqual(said, [GO, GO, GO, GO, GO, HOLD])

    def test_a_look_elsewhere_is_no_look_at_this_page(self) -> None:
        """Cards, files and the PC are no page's; and two tabs read in turn are no page that changes."""
        self.context.web = SimpleNamespace(book=SimpleNamespace(address=lambda _n: ""))
        for name, args in (("propose_action", {"lines": ["To-do: water plants"]}), ("write_file", {"name": "a", "text": "b"})):
            self.guard = RepeatGuard()
            said = []
            for number in range(4):
                said.append(self.do(name, "Done.", **args))
                self.do("read_more", page_text(f"Address: {PAGE}\nabc{'xyz'[number % 3]}q defgh{'ijk'[number % 3]} lmnop{number}"))
            self.assertEqual(said, [GO, GO, HOLD, STOP])

    def test_the_next_months_of_a_date_picker(self) -> None:
        self.do("list_controls", page_text("Next month"))
        said = []
        for month in ("January", "February", "March", "April", "May", "June", "July", "August", "September"):
            said.append(self.do("click", "Clicked.", ref="e7"))
            self.do("list_controls", page_text(f"Next month {month} 2027"))
        self.assertEqual(set(said), {GO})

    def test_the_owner_s_word_gives_the_warning_back(self) -> None:
        for ref in ("e1", "e2"):
            self.assertEqual(self.many(3, "click", "Clicked.", ref=ref), [GO, GO, HOLD])
        self.guard.owner_spoke("carry on")
        self.assertEqual(self.many(3, "click", "Clicked.", ref="e3"), [GO, GO, HOLD])

    def test_a_plain_number_of_the_owner_s(self) -> None:
        self.guard = RepeatGuard("skip three songs")
        self.assertEqual(self.many(4, "pc_control", "Skipped.", kind="media", action="next"), [GO, GO, GO, HOLD])
        self.guard = RepeatGuard("put 8 tickets in the basket on example.org")
        self.do("list_controls", page_text("Tickets 0"))
        said = []
        for number in range(1, 9):
            said.append(self.do("click", "Clicked.", ref="e7"))
            self.do("list_controls", page_text(f"Tickets {number}"))
        self.assertEqual(set(said), {GO})
        self.assertEqual([repeats.owner_number(words) for words in ("at 9:30", "a 1300 dollar one", "two or 6 of them", "")],
                         [0, 1, 6, 0])

    def test_as_often_as_the_owner_asked(self) -> None:
        for goal, times in (("click Add Element five times", 5), ("Press + 8 times, then stop", 8), ("give it 12 clicks", 12)):
            with self.subTest(goal=goal):
                self.guard = RepeatGuard(goal)
                self.assertEqual(self.many(times + 1, "click", "Clicked.", ref="e7"), [GO] * times + [HOLD])
        self.guard = RepeatGuard("click it 900 times")
        self.assertEqual(self.many(40, "click", "Clicked.", ref="e7").count(GO), repeats.OWNER_TIMES_MAX)
        self.guard = RepeatGuard("click it")
        self.guard.owner_spoke("do it four more times")
        self.assertEqual(self.many(5, "click", "Clicked.", ref="e7"), [GO] * 4 + [HOLD])
        self.assertEqual([repeats.owner_times(words) for words in ("", "at 9 on Friday", "a 13 inch laptop", "New York Times")],
                         [0, 0, 0, 0])

    def test_the_same_words_typed_or_the_same_card_made_again(self) -> None:
        for name, args in (("type_text", {"ref": "e1", "text": "Ada"}), ("propose_action", {"lines": ["To-do: water plants"]}),
                           ("write_file", {"name": "a.md", "text": "same"})):
            with self.subTest(tool=name):
                self.guard = RepeatGuard()
                self.assertEqual(self.many(4, name, "Done.", **args), [GO, GO, HOLD, STOP])

    def test_a_file_written_better_each_time_is_no_repeat(self) -> None:
        said = [self.do("write_file", "Written.", name="a.md", text=f"draft {number}") for number in range(10)]
        self.assertEqual(set(said), {GO})

    def test_a_call_that_waits_for_the_owner_s_click_was_not_made(self) -> None:
        for _ in range(6):
            key, verdict = self.guard.before(BY_NAME["pc_control"], {"kind": "volume", "action": "set", "level": 30},
                                             self.context)
            self.assertEqual(verdict, GO)
            self.guard.dropped(key)

    def test_two_of_one_kind_side_by_side_count_as_two(self) -> None:
        said: list[str] = []
        gate = threading.Barrier(8)

        def click() -> None:
            gate.wait()
            said.append(self.guard.before(BY_NAME["click"], {"ref": "e7"}, self.context)[1])

        threads = [threading.Thread(target=click) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5)
        self.assertEqual(said.count(GO), repeats.CHANGE_LIMIT)
        self.assertEqual(said.count(HOLD), 1)


class ControlTests(DriveCase):
    """Refs as a real list gives them: a page that numbers its controls anew each time hides nothing."""

    def key(self, ref: str) -> str:
        return call_key(BY_NAME["click"], {"ref": ref}, self.context)

    def test_a_control_that_moved_in_the_list_is_the_same_one(self) -> None:
        self.ready()
        before = self.key("e7")                 # "Show more"
        self.page().controls.insert(0, FakeControl("button", "Close banner"))
        self.listed()
        self.assertEqual(self.key("e8"), before)
        self.assertNotEqual(self.key("e7"), before)

    def test_a_button_with_a_countdown_in_its_name(self) -> None:
        self.browser.pages[FORM_URL] = form_page(controls=[FakeControl("button", "Resend (29s)"), FakeControl("button", "Page 2")])
        self.ready()
        resend, page = self.key("e1"), self.key("e2")
        self.page().controls = [FakeControl("button", "Resend (12s)"), FakeControl("button", "Page 3")]
        self.listed()
        self.assertEqual(self.key("e1"), resend)
        self.assertNotEqual(self.key("e2"), page)

    def test_an_app_that_changes_its_address_in_place(self) -> None:
        """Next through the steps of a form that moves on with no load: the session still has the page's first address, the
        list the new one."""
        steps = ("your name street town", "school degree major", "work employer dates", "visa sponsor status", "upload letter sign")
        self.browser.pages[FORM_URL] = form_page(controls=[FakeControl("button", "Next")])
        self.ready()
        guard = RepeatGuard()
        said = []
        for number, words in enumerate(steps):
            key, verdict = guard.before(BY_NAME["click"], {"ref": "e1"}, self.context)
            said.append(verdict)
            guard.after(key, BY_NAME["click"], ToolResult("Clicked."), self.context)
            look = BY_NAME["list_controls"]
            key, _verdict = guard.before(look, {}, self.context)
            guard.after(key, look, ToolResult(page_text(f"Address: {FORM_URL}/step{number}\n{words}")), self.context)
        self.assertEqual(set(said), {GO})

    def test_a_look_at_another_tab_is_none_at_this_one(self) -> None:
        self.ready()
        guard, look = RepeatGuard(), BY_NAME["list_controls"]
        said = []
        for number in range(4):
            key, verdict = guard.before(BY_NAME["click"], {"ref": "e7"}, self.context)
            said.append(verdict)
            with mock.patch.object(self.session, "tab_shown", return_value=2):
                guard.after(key, look, ToolResult(page_text(f"amber{number}x brook cedar delta")), self.context)
        self.assertEqual(said, [GO, GO, HOLD, STOP])

    def test_two_of_one_name_are_told_apart(self) -> None:
        self.browser.pages[FORM_URL] = form_page(controls=[FakeControl("button", "Add"), FakeControl("button", "Add")])
        self.ready()
        self.assertNotEqual(self.key("e1"), self.key("e2"))


class LoopRunTests(RunCase):
    """Whole runs: the real endpoint and runner, a fake engine that loops."""

    def looped(self, call: Any, *, times: int = 12, wrap: bool = True) -> list[dict[str, Any]]:
        heard: list[dict[str, Any]] = []

        def script(engine: FakeEngine) -> None:
            engine.wait_message()
            for number in range(times):
                heard.append(call(engine, number))
                if ar.repeats.STOP_TEXT in engine.text_of(heard[-1]):
                    break
            if wrap:
                engine.call("finish", summary="I read it.", outcome="partial")
            engine.end_turn("Stopping.")

        self.script = script
        return heard

    def test_a_task_that_reads_one_file_for_ever_is_told_then_stopped(self) -> None:
        self.folder.write("a.md", "same words")
        heard = self.looped(lambda engine, _n: engine.call("read_file", name="a.md"))
        with self.assertLogs("briefing_reader.agent.runner", "INFO") as logs:
            self.go(self.script)
            end = self.end()
        texts = [self.engine.text_of(result) for result in heard]
        self.assertEqual(len(texts), 5)
        self.assertIn("same words", texts[2])                   # told, and it still has what it read
        self.assertIn(repeats.TELL_TEXT, texts[2])
        self.assertEqual(sum(repeats.TELL_TEXT in text for text in texts), 1)
        self.assertEqual((end.outcome, end.code), ("partial", ar.C_REPEATED))
        self.assertEqual(end.summary, ar.REPEATED_REPORT + "I read it.")
        self.assertNotIn("a.md", "\n".join(logs.output))
        self.assertNotIn("same words", "\n".join(logs.output))

    def test_a_done_in_the_wrap_up_is_never_done(self) -> None:
        def script(engine: FakeEngine) -> None:
            engine.wait_message()
            for _ in range(5):
                engine.call("list_files")
            engine.call("finish", summary="All of it.", outcome="done")
            engine.end_turn()

        self.go(script)
        self.assertEqual(self.end().outcome, "partial")

    def test_with_no_report_it_ends_in_jarvis_s_own_words(self) -> None:
        def script(engine: FakeEngine) -> None:
            engine.wait_message()
            for _ in range(5):
                engine.call("list_files")
            engine.end_turn("I'll stop.")
            engine.wait_message()
            engine.end_turn("Still nothing.")

        self.go(script)
        end = self.end()
        self.assertEqual((end.outcome, end.code, end.own_words), ("partial", ar.C_REPEATED, True))
        self.assertIn("kept repeating the same step", end.summary)

    def test_a_loop_that_heeds_the_first_word_goes_on_to_done(self) -> None:
        def script(engine: FakeEngine) -> None:
            engine.wait_message()
            for _ in range(3):
                last = engine.call("list_files")
            assert repeats.TELL_TEXT in engine.text_of(last)
            engine.call("write_file", name="b.md", text="something else")
            engine.call("finish", summary="Wrote it.", outcome="done", outputs=["b.md"])
            engine.end_turn()

        self.go(script)
        end = self.end()
        self.assertEqual((end.outcome, end.code), ("done", ar.C_FINISHED))

    def drive_run(self, script: Any, site: dict[str, FakePage]) -> None:
        self.browser = FakeDriveBrowser(site)
        self.session = drive.DriveSession(self.browser, caps=drive.DriveCaps())
        self.go(script, goal=f"open {FORM_URL} and press Show more until it ends", extra_tools=tools.DRIVE_TOOLS,
                timing=TIMING, web=self.session, firewall=WebFirewall(self.session.book, link_of=self.session.link_address))

    def test_the_continue_button_pressed_for_ever(self) -> None:
        """What Open Ultron's own did (eight clicks of one Continue): here two are made, the third is not."""
        heard: list[str] = []

        def script(engine: FakeEngine) -> None:
            engine.wait_message()
            engine.call("open_page", url=FORM_URL)
            for _ in range(8):
                listed = engine.text_of(engine.call("list_controls"))
                if repeats.STOP_TEXT in listed or ar.WRAP_UP_TOOL_TEXT in listed:
                    break
                heard.append(engine.text_of(engine.call("click", ref="e7")))
            engine.call("finish", summary="The button does nothing.", outcome="partial")
            engine.end_turn()

        self.drive_run(script, pages())
        end = self.end()
        self.assertEqual((end.outcome, end.code), ("partial", ar.C_REPEATED))
        self.assertEqual(len(self.browser.clicks), 2)
        self.assertEqual(heard[2:], [repeats.HOLD_TEXT, repeats.STOP_TEXT])

    def test_while_the_owner_has_a_card_it_is_refused_and_the_card_stands(self) -> None:
        said: list[str] = []
        waited = threading.Event()

        def script(engine: FakeEngine) -> None:
            engine.wait_message()
            engine.call("ask_owner", question="Blue or Red?", choices=["Blue", "Red"])
            for _ in range(6):
                said.append(engine.text_of(engine.call("list_files")))
            waited.set()
            engine.end_turn("Waiting.")
            engine.wait_message()
            engine.call("finish", summary="Blue, then.", outcome="done")
            engine.end_turn()

        run = self.go(script, timing=replace(TIMING))
        question = self.question()
        self.assertTrue(waited.wait(10))
        self.until(lambda: run._idle)
        self.assertTrue(run.answer(question.id, "Blue"))
        self.assertEqual(self.end().outcome, "done")            # never wound up: the owner's answer started it afresh
        self.assertNotIn(repeats.STOP_TEXT, said)


if __name__ == "__main__":
    unittest.main()
