"""Tests for briefing_reader.ask.stream: the init guard, the result, and the engine loop's kills.

Every run is a recorded (invented) stream from tests/fixtures/ask played by a fake process; the
timeouts run on a fake clock, so nothing waits and claude.exe is never started.
"""

from __future__ import annotations

import json
import logging
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path

from briefing_reader.ask import stream as st
from briefing_reader.ask.stream import (
    CANCELLED,
    CLI_UNSUPPORTED,
    ERROR,
    GARBLED,
    GUARD,
    LIMIT,
    MAX_TURNS,
    NOT_SIGNED_IN,
    SCHEMA_RETRIES,
    TIMEOUT,
    GuardTrip,
    check_init,
    run_planner,
)
from tests.ask_fakes import NOW, FakeClock, FakeProcess, FakeRunner, init_event, plan_stream, result_event, stream

ARGV = ["claude.exe", "-p"]


class Engine(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()

    def run_with(self, process: FakeProcess | list[str], *, allow_search: bool = False,
                 cancel: threading.Event | None = None, timeout_s: float = 90.0) -> st.RunResult:
        runner = FakeRunner(process, clock=self.clock)
        self.runner = runner
        return run_planner(runner, ARGV, "the prompt", env={"PATH": "x"}, cwd=Path("."), timeout_s=timeout_s,
                           allow_search=allow_search, cancel=cancel, clock=self.clock, now=lambda: NOW)

    def process(self) -> FakeProcess:
        return self.runner.processes[-1]


class InitGuardTests(unittest.TestCase):
    def test_the_init_ask_allows(self) -> None:
        init = check_init(init_event())
        self.assertEqual((init.api_key_source, init.tools, init.mcp_servers, init.structured_tool),
                         ("none", ("StructuredOutput",), 0, True))
        self.assertEqual((init.model, init.version), ("claude-sonnet-4-5-20250929", "2.1.293"))
        self.assertFalse(check_init(init_event(tools=[])).structured_tool)

    def test_trips(self) -> None:
        cases = {
            "api_key_source": [init_event(apiKeySource="ANTHROPIC_API_KEY"), init_event(apiKeySource="apiKeyHelper"),
                               {k: v for k, v in init_event().items() if k != "apiKeySource"}],
            "mcp_servers": [init_event(mcp_servers=[{"name": "x", "status": "connected"}]), init_event(mcp_servers=None)],
            "tools": [init_event(tools=["Bash"]), init_event(tools=["StructuredOutput", "WebFetch"]),
                      init_event(tools="StructuredOutput"), init_event(tools=[1])],
            "not_init": [{"type": "assistant"}, init_event(subtype="status")],
        }
        for reason, events in cases.items():
            for event in events:
                with self.subTest(reason=reason, event=event.get("apiKeySource", event.get("tools"))):
                    with self.assertRaises(GuardTrip) as caught:
                        check_init(event)
                    self.assertEqual(caught.exception.reason, reason)


class ResultTests(Engine):
    def test_success_with_structured_output(self) -> None:
        result = self.run_with(stream("success"))
        self.assertIsNone(result.failure)
        plan = result.plan
        self.assertTrue(plan.say.startswith("Right."))
        self.assertEqual(len(plan.lines), 2)
        self.assertTrue(plan.lines[0].startswith("Move: acct=work"))
        self.assertIsNone(plan.search)
        self.assertFalse(plan.via_fallback)
        self.assertEqual((result.stats.turns, result.stats.input_tokens, result.stats.output_tokens,
                          result.stats.cache_read_tokens, result.stats.duration_ms, result.stats.exit_code),
                         (2, 5200, 420, 3000, 8400, 0))
        self.assertEqual(result.outcome, "ok")
        self.assertFalse(self.process().killed)
        self.assertTrue(self.process().closed)
        self.assertEqual(self.runner.started[0].stdin, "the prompt")
        self.assertNotIn("the prompt", self.runner.started[0].argv)

    def test_the_mail_search_only_when_allowed(self) -> None:
        allowed = self.run_with(stream("search"), allow_search=True)
        self.assertEqual(allowed.plan.search, st.MailSearch("work", "from:ana@example.edu subject:budget newer_than:30d",
                                                            "the budget email from Ana"))
        self.assertEqual(allowed.plan.lines, ())
        self.assertIsNone(self.run_with(stream("search"), allow_search=False).plan.search)

    def test_structured_tool_but_no_structured_output_is_garbled(self) -> None:
        result = self.run_with(stream("no_structured_with_tool"))
        self.assertEqual(result.failure.kind, GARBLED)

    def test_fallback_only_when_init_had_no_structured_tool(self) -> None:
        as_json = self.run_with(stream("fallback_json"))
        self.assertTrue(as_json.plan.via_fallback)
        self.assertEqual(len(as_json.plan.lines), 2)
        self.assertTrue(as_json.plan.say)
        as_lines = self.run_with(stream("fallback_lines"))
        self.assertEqual([line.split(":")[0] for line in as_lines.plan.lines], ["Move", "Email"])
        self.assertEqual(as_lines.plan.say, "")
        prose = [stream("fallback_lines")[0], json.dumps(result_event(None, result="I can't help with that."))]
        self.assertEqual(self.run_with(prose).failure.kind, GARBLED)

    def test_shape_is_checked_locally(self) -> None:
        bad_plans = [{"say": "x" * 301, "lines": []}, {"say": "ok", "lines": ["a"] * 9},
                     {"say": "ok", "lines": ["x" * 12001]}, {"say": "ok"}, {"say": 3, "lines": []},
                     {"say": "ok", "question": "q" * 201, "lines": []}, ["not", "a", "dict"],
                     {"say": "ok", "lines": [], "gmail_search": {"account": "work", "query": "q" * 201, "why": ""}}]
        for plan in bad_plans:
            with self.subTest(plan=str(plan)[:40]):
                result = self.run_with(plan_stream(plan) if isinstance(plan, dict) else
                                       [stream("success")[0], json.dumps(result_event(plan))], allow_search=True)
                self.assertEqual(result.failure.kind, GARBLED)
        good = self.run_with(plan_stream({"say": "Fine.\nNext\u2028line", "lines": ["  Move: x ", " "]}))
        self.assertEqual((good.plan.say, good.plan.lines), ("Fine. Next line", ("Move: x",)))

    def test_error_subtypes(self) -> None:
        self.assertEqual(self.run_with(stream("max_turns")).failure.kind, MAX_TURNS)
        self.assertEqual(self.run_with(stream("schema_retries")).failure.kind, SCHEMA_RETRIES)
        limit = self.run_with(stream("limit")).failure
        self.assertEqual(limit.kind, LIMIT)
        self.assertEqual(limit.message, "Your Claude plan's usage limit is reached (it resets 3pm (Europe/London)); "
                                        "nothing was proposed")
        epoch = [stream("success")[0], json.dumps(result_event(None, subtype="success", is_error=True,
                                                               result="Claude AI usage limit reached|1791900000"))]
        self.assertRegex(self.run_with(epoch).failure.message, r"resets \d{1,2}:\d\d [AP]M")
        status = [stream("success")[0], json.dumps(result_event(None, subtype="error_during_execution", is_error=True,
                                                                result="", api_error_status=429))]
        self.assertEqual(self.run_with(status).failure.kind, LIMIT)
        other = [stream("success")[0], json.dumps(result_event(None, subtype="error_during_execution", is_error=True,
                                                               result="Something odd"))]
        self.assertEqual(self.run_with(other).failure.kind, ERROR)

    def test_a_sign_in_error_before_init_is_never_a_plan(self) -> None:
        result = self.run_with(stream("auth_error"))
        self.assertEqual(result.failure.kind, NOT_SIGNED_IN)
        self.assertIsNone(result.plan)
        sneaky = [json.dumps(result_event({"say": "ok", "lines": []}))]   # a result with a plan but no init
        self.assertEqual(self.run_with(sneaky).failure.kind, GUARD)


def nested(levels: int, inner: str = "1") -> str:
    """JSON text of lists ``levels`` deep around ``inner``: [[[1]]]."""
    return "[" * levels + inner + "]" * levels


def deep_event(value_text: str) -> str:
    """An event line whose "v" is ``value_text`` (the event's own object is level 1)."""
    return '{"type": "x", "v": ' + value_text + ', "after": "kept"}'


class DepthTests(Engine):
    """parse_event reads a line with depth_bounded: an array or object nested past EVENT_DEPTH is null, the rest of the
    line as it came, so a value the model nested too deep loses only itself; nothing in reading a line raises."""

    def test_at_the_bound_a_line_parses_as_it_came(self) -> None:
        line = deep_event(nested(st.EVENT_DEPTH - 1))                      # its deepest list is level EVENT_DEPTH
        self.assertEqual(st.depth_bounded(line), line)
        self.assertEqual(st.parse_event(line), json.loads(line))
        for name in ("success", "research_success", "research_parallel", "garbage", "fallback_json"):
            for recorded in stream(name):
                self.assertEqual(st.depth_bounded(recorded), recorded, name)        # every recorded line as it came

    def test_past_it_that_value_is_null_and_the_rest_kept(self) -> None:
        for levels in (st.EVENT_DEPTH, st.EVENT_DEPTH + 1, 3_000, 100_000):
            with self.subTest(levels=levels):
                event = st.parse_event(deep_event(nested(levels)))
                self.assertEqual(event["v"], json.loads(nested(st.EVENT_DEPTH - 1, "null")))
                self.assertEqual(event["after"], "kept")
        inside = "[" + nested(st.EVENT_DEPTH - 2) + ', 7, {"a": ' + nested(st.EVENT_DEPTH) + '}, "z"]'
        event = st.parse_event(deep_event(inside))
        self.assertEqual(event["v"][0], json.loads(nested(st.EVENT_DEPTH - 2)))   # level EVENT_DEPTH: kept whole
        self.assertEqual(event["v"][1:3], [7, {"a": json.loads(nested(st.EVENT_DEPTH - 3, "null"))}])
        self.assertEqual((event["v"][3], event["after"]), ("z", "kept"))
        objects = deep_event('{"k": ' * st.EVENT_DEPTH + "1" + "}" * st.EVENT_DEPTH)
        found = st.parse_event(objects)["v"]
        for _level in range(st.EVENT_DEPTH - 2):
            found = found["k"]
        self.assertEqual(found, {"k": None})                                       # objects count the same

    def test_brackets_inside_a_string_stay_text(self) -> None:
        words = '[[[{{{ "quoted" \\ ]]] }}} ' + "[" * 200 + " \\\\" + '\\"'
        text = json.dumps(words)                                                    # its quotes and backslashes escaped
        line = deep_event(nested(st.EVENT_DEPTH - 1, text))
        self.assertEqual(st.depth_bounded(line), line)
        self.assertEqual(json.loads(nested(st.EVENT_DEPTH - 1, text)), st.parse_event(line)["v"])
        beside = deep_event("[" + text + ", " + nested(st.EVENT_DEPTH + 5) + ", " + text + "]")
        self.assertEqual(st.parse_event(beside)["v"], [words, json.loads(nested(st.EVENT_DEPTH - 2, "null")), words])

    def test_reading_never_raises(self) -> None:
        for garbage in ('{"type": "x", "v": "never ends', '{"type": "x", "v": ' + "[" * 10_000,
                        "[" * 100_000 + "]" * 99_999, '{"type": "x", "v": ' + nested(200, '"open'),
                        '{"type": "x", "v": ' + "{" * 5_000):
            with self.subTest(garbage=garbage[:24]):
                self.assertIsNone(st.parse_event(garbage))
        fallback = json.dumps({"say": "ok", "lines": ["Move: x"], "frames": "DEEP"}).replace('"DEEP"', nested(10_000))
        result = self.run_with([stream("fallback_json")[0], json.dumps(result_event(None, result=fallback))])
        self.assertIsNone(result.failure, result.failure)                           # the fallback's JSON is read so too
        self.assertEqual((result.plan.say, result.plan.lines), ("ok", ("Move: x",)))

    def test_a_ten_thousand_deep_frame_loses_only_itself(self) -> None:
        plan = {"say": "It comes to one, sir.", "question": "", "lines": ["Move: x"],
                "frames": [{"kind": "maths", "title": "Deep", "steps": [{"expr": "DEEP"}], "answer": {"expr": 1}}]}
        deep = '["-", ' * 10_000 + '"x"' + "]" * 10_000                            # as the CLI prints the model's JSON
        lines = [line.replace('"DEEP"', deep) for line in plan_stream(plan)]
        self.assertEqual(sum(deep in line for line in lines), 2)                   # the assistant and the result line
        runner = FakeRunner(lines, clock=self.clock)
        result = run_planner(runner, ARGV, "p", env={"PATH": "x"}, cwd=Path("."), timeout_s=90.0, allow_search=False,
                             clock=self.clock, now=lambda: NOW, capture=True)
        self.assertIsNone(result.failure, result.failure)
        self.assertEqual((result.plan.say, result.plan.lines), (plan["say"], ("Move: x",)))
        self.assertEqual(dict(result.plan.frames.dropped), {"depth": 1})
        self.assertLess(len(result.reply), 20_000)                                 # the LIVE view's block stays small

    def test_the_raw_reply_is_never_huge(self) -> None:
        plan = {"say": "x", "question": "", "lines": []}
        self.assertEqual(st.raw_reply(result_event(plan)), json.dumps(plan, indent=2, ensure_ascii=False))
        wide = {"say": "x", "frames": [json.loads(nested(st.EVENT_DEPTH - 6, "[" + ",".join(["1"] * 50_000) + "]"))]}
        compact = json.dumps(wide, ensure_ascii=False, separators=(",", ":"))
        self.assertGreater(len(json.dumps(wide, indent=2)), 50 * len(compact))        # indented: over 6 MB
        self.assertEqual(st.raw_reply(result_event(wide)), compact)                    # so it comes as it came
        self.assertEqual(st.raw_reply(result_event(None, result="text")), "text")


class KillTests(Engine):
    def assert_killed(self, result: st.RunResult, kind: str, detail: str = "") -> None:
        self.assertEqual(result.failure.kind, kind)
        if detail:
            self.assertEqual(result.failure.detail, detail)
        self.assertIsNone(result.plan)
        self.assertTrue(self.process().killed)
        self.assertTrue(self.process().closed)

    def test_guard_trips_kill_the_process(self) -> None:
        for name, detail in (("api_key", "api_key_source"), ("mcp", "mcp_servers"), ("bash_tool", "tools"),
                             ("tool_use", "tool_use")):
            with self.subTest(name=name):
                self.assert_killed(self.run_with(stream(name)), GUARD, detail)

    def test_claude_codes_own_system_events_before_the_init_are_skipped(self) -> None:
        """Claude Code 2.1.325 sends {"type": "system", "subtype": "ui_invalidate"} before its init when
        DISABLE_TELEMETRY is set (every standing run): the run goes on, the init is still checked."""
        housekeeping = json.dumps({"type": "system", "subtype": "ui_invalidate", "session_id": "s", "uuid": "u"})
        result = self.run_with([housekeeping, housekeeping] + stream("success"))
        self.assertIsNone(result.failure, result.failure)
        self.assertIsNotNone(result.init)
        self.assertEqual(len(result.plan.lines), 2)

    def test_too_many_system_events_before_the_init_trip_the_guard(self) -> None:
        housekeeping = json.dumps({"type": "system", "subtype": "ui_invalidate"})
        result = self.run_with([housekeeping] * (st.PRE_INIT_SYSTEM_MAX + 1) + stream("success"))
        self.assert_killed(result, GUARD, st.PRE_INIT)

    def test_anything_else_before_the_init_still_trips_the_guard(self) -> None:
        housekeeping = json.dumps({"type": "system", "subtype": "ui_invalidate"})
        lines = stream("success")
        result = self.run_with([housekeeping, lines[1]] + lines)
        self.assert_killed(result, GUARD, "not_init")

    def test_no_init_within_20_seconds(self) -> None:
        result = self.run_with(FakeProcess([], clock=self.clock, hang=True))
        self.assert_killed(result, GUARD, "no_init")
        self.assertGreaterEqual(self.clock.t - 1000.0, 20.0)
        self.assertLess(self.clock.t - 1000.0, 21.0)

    def test_overall_timeout(self) -> None:
        result = self.run_with(FakeProcess(stream("success")[:2], clock=self.clock, hang=True), timeout_s=90)
        self.assert_killed(result, TIMEOUT)
        self.assertEqual(result.failure.message, "Took too long; nothing was proposed")
        self.assertLess(self.clock.t - 1000.0, 91.0)

    def test_cancel(self) -> None:
        cancel = threading.Event()
        process = FakeProcess(stream("success")[:1], clock=self.clock, hang=True, cancel_after=3, cancel=cancel)
        result = self.run_with(process, cancel=cancel)
        self.assert_killed(result, CANCELLED)
        self.assertLess(self.clock.t - 1000.0, 1.0)   # checked every POLL_S: well within a second

    def test_line_too_long(self) -> None:
        self.assert_killed(self.run_with(FakeProcess(stream("success"), clock=self.clock, too_long_at=1)), GARBLED,
                           "line_too_long")

    def test_truncated_stream_and_unknown_option(self) -> None:
        truncated = self.run_with(FakeProcess(stream("truncated"), clock=self.clock, exit_code=1))
        self.assertEqual((truncated.failure.kind, truncated.failure.detail), (ERROR, "exit 1"))
        unknown = self.run_with(FakeProcess([], clock=self.clock, exit_code=1,
                                            stderr="error: unknown option '--permission-prompts'"))
        self.assertEqual(unknown.failure.kind, CLI_UNSUPPORTED)
        logged_out = self.run_with(FakeProcess([], clock=self.clock, exit_code=1,
                                               stderr="Not logged in. Please run /login"))
        self.assertEqual(logged_out.failure.kind, NOT_SIGNED_IN)

    def test_garbage_lines_are_skipped_never_logged(self) -> None:
        with self.assertLogs("briefing_reader.ask.stream", level="INFO") as logs:
            result = self.run_with(stream("garbage"))
        self.assertIsNone(result.failure, result.failure)
        self.assertEqual(len(result.plan.lines), 2)
        text = "\n".join(logs.output)
        self.assertIn("skipped 3 unreadable output line(s)", text)   # prose, broken JSON, a JSON list
        self.assertNotIn("Debugger", text)

    def test_start_failure(self) -> None:
        class Broken(FakeRunner):
            def start(self, argv, *, stdin_text, env, cwd):  # type: ignore[no-untyped-def]
                raise FileNotFoundError("gone")

        with self.assertLogs("briefing_reader.ask.stream", level="WARNING"):
            result = run_planner(Broken(), ARGV, "p", env={}, cwd=Path("."), timeout_s=90, allow_search=False,
                                 clock=self.clock)
        self.assertEqual((result.failure.kind, result.failure.detail), (ERROR, "start"))


class RateLimitTests(Engine):
    """Claude Code's rate_limit_event (2.1.293): extra usage or the plan's limit stops the run."""

    @staticmethod
    def with_event(info: dict) -> list[str]:
        lines = stream("success")
        event = {"type": "rate_limit_event", "rate_limit_info": info, "uuid": "u1", "session_id": "s1"}
        return [lines[0], json.dumps(event)] + lines[1:]

    def test_extra_usage_stops_the_run_and_no_plan_is_accepted(self) -> None:
        result = self.run_with(stream("overage"))   # recorded shape: rejected on the plan, overage allowed
        self.assertEqual((result.failure.kind, result.failure.detail), (LIMIT, st.OVERAGE))
        self.assertEqual(result.failure.message, st.OVERAGE_MESSAGE)
        self.assertIn("claude.ai/settings/usage", result.failure.message)
        self.assertIsNone(result.plan)
        self.assertTrue(self.process().killed)
        self.assertTrue(result.limit.overage)
        self.assertEqual(result.limit.resets_at.timestamp(), 1791401400)
        self.assertEqual(self.process().lines[-1][:20], '{"type": "result", "')   # stopped before the result

    def test_every_extra_usage_sign_stops_it(self) -> None:
        for info in ({"status": "allowed", "isUsingOverage": True},
                     {"status": "allowed", "overageInUse": True},
                     {"status": "allowed_warning", "rateLimitType": "overage"},
                     {"status": "rejected", "overageStatus": "allowed_warning"}):
            with self.subTest(info=info):
                result = self.run_with(self.with_event(info))
                self.assertEqual((result.failure.kind, result.failure.detail), (LIMIT, st.OVERAGE))
                self.assertTrue(self.process().killed)

    def test_the_plans_own_limit_stops_it_too(self) -> None:
        reset = int(NOW.timestamp()) + 2 * 3600
        result = self.run_with(self.with_event({"status": "rejected", "rateLimitType": "five_hour",
                                                "resetsAt": reset, "overageStatus": "rejected",
                                                "overageDisabledReason": "org_level_disabled"}))
        self.assertEqual((result.failure.kind, result.failure.detail), (LIMIT, st.REJECTED))
        self.assertFalse(result.limit.overage)
        self.assertEqual(result.failure.message, "Your Claude plan's usage limit is reached (it resets 11:30 AM); "
                                                 "nothing was proposed")
        self.assertTrue(self.process().killed)

    def test_plan_usage_within_the_limit_goes_on(self) -> None:
        for info in ({"status": "allowed", "rateLimitType": "five_hour", "utilization": 0.4},
                     {"status": "allowed_warning", "rateLimitType": "seven_day", "isUsingOverage": False},
                     {"status": "allowed", "rateLimitType": "seven_day_overage_included", "isUsingOverage": False},
                     "not a dict", None):
            with self.subTest(info=info):
                result = self.run_with(self.with_event(info))
                self.assertIsNone(result.failure, result.failure)
                self.assertIsNone(result.limit)
                self.assertEqual(len(result.plan.lines), 2)

    def test_a_rate_limit_event_before_init_is_still_a_limit(self) -> None:
        lines = self.with_event({"status": "allowed", "isUsingOverage": True})
        result = self.run_with([lines[1], lines[0]] + lines[2:])
        self.assertEqual((result.failure.kind, result.failure.detail), (LIMIT, st.OVERAGE))

    def test_the_signal_reads_only_the_fields_it_needs(self) -> None:
        self.assertIsNone(st.rate_limit_signal({"type": "assistant", "rate_limit_info": {"isUsingOverage": True}}))
        signal = st.rate_limit_signal({"type": "rate_limit_event",
                                       "rate_limit_info": {"isUsingOverage": True, "resetsAt": "soon"}},
                                      now=lambda: NOW)
        self.assertEqual(signal, st.LimitSignal(True, None))

    def test_a_reset_time_is_the_local_clocks_at_that_moment(self) -> None:
        """P2.R (item 18): with the PC's own clock a reset is said in the offset in force AT it - a summer-time change
        between now and then (January and July: one of them is across it wherever the PC's zone has one) never
        shifts it by an hour, as today's offset applied to it did; a clock in another fixed zone keeps its zone."""
        year = datetime.now().year
        for month in (1, 7):
            reset = int(datetime(year, month, 15, 19, 30, tzinfo=timezone.utc).timestamp())
            with self.subTest(month=month):
                signal = st.rate_limit_signal({"type": "rate_limit_event", "rate_limit_info": {
                    "isUsingOverage": True, "resetsAt": reset}}, now=lambda: datetime.now().astimezone())
                local = datetime.fromtimestamp(reset)                      # the PC's wall clock then
                self.assertEqual(signal.resets_at.replace(tzinfo=None), local)
                self.assertEqual(signal.resets_at.timestamp(), reset)
        signal = st.rate_limit_signal({"type": "rate_limit_event", "rate_limit_info": {
            "isUsingOverage": True, "resetsAt": int(NOW.timestamp()) + 3 * 3600}}, now=lambda: NOW)
        self.assertEqual((signal.resets_at.utcoffset(), signal.resets_at.hour), (NOW.utcoffset(), 12))

    def test_clock_words(self) -> None:
        self.assertEqual(st.clock_words(NOW.replace(hour=14, minute=5), NOW), "2:05 PM")
        self.assertEqual(st.clock_words(NOW.replace(hour=0, minute=0) + st.timedelta(days=3), NOW), "Sat 12:00 AM")


class ProgressTests(Engine):
    """progress= and capture= (the LIVE view): reported in order, never changing the run."""

    def run_live(self, process: FakeProcess | list[str], *, progress=None, capture: bool = False,
                 cancel: threading.Event | None = None, allow_search: bool = False) -> st.RunResult:
        self.runner = FakeRunner(process, clock=self.clock)
        return run_planner(self.runner, ARGV, "the prompt", env={"PATH": "x"}, cwd=Path("."), timeout_s=90.0,
                           allow_search=allow_search, cancel=cancel, clock=self.clock, now=lambda: NOW,
                           progress=progress, capture=capture)

    def test_progress_in_order(self) -> None:
        heard: list[tuple[str, object]] = []
        result = self.run_live(stream("success"), progress=lambda what, value: heard.append((what, value)))
        self.assertIsNone(result.failure)
        self.assertEqual([what for what, _value in heard], ["started", "init", "turn", "result"])
        self.assertEqual(heard[1][1], result.init)
        self.assertEqual([value for what, value in heard if what == "turn"], [1])

    def test_stopped_is_reported_with_the_failure(self) -> None:
        heard: list[tuple[str, object]] = []
        result = self.run_live(stream("api_key"), progress=lambda what, value: heard.append((what, value)))
        self.assertEqual(result.failure.kind, GUARD)
        self.assertEqual(heard[-1], ("stopped", result.failure))
        cancel = threading.Event()
        heard.clear()
        process = FakeProcess(stream("success")[:1], clock=self.clock, hang=True, cancel_after=3, cancel=cancel)
        result = self.run_live(process, cancel=cancel, progress=lambda what, value: heard.append((what, value)))
        self.assertEqual([what for what, _value in heard], ["started", "init", "stopped"])
        self.assertEqual(heard[-1][1].kind, CANCELLED)

    def test_a_raising_callback_changes_nothing(self) -> None:
        def broken(_what: str, _value: object) -> None:
            raise RuntimeError("listener")

        for name in ("success", "api_key", "max_turns", "auth_error", "fallback_json"):
            with self.subTest(name=name):
                plain = self.run_live(stream(name))
                self.clock = FakeClock()
                noisy = self.run_live(stream(name), progress=broken)
                self.clock = FakeClock()
                self.assertEqual(noisy, plain)

    def test_capture_keeps_the_raw_reply(self) -> None:
        plan = {"say": "Caf\u00e9 at two.", "question": "", "lines": ["Move: x"]}
        captured = self.run_live(plan_stream(plan), capture=True)
        self.assertEqual(captured.reply, json.dumps(plan, indent=2, ensure_ascii=False))
        self.assertIn("Caf\u00e9", captured.reply)
        plain = self.run_live(plan_stream(plan))
        self.assertEqual(plain.reply, "")
        self.assertEqual(plain.plan, captured.plan)
        fallback = self.run_live(stream("fallback_json"), capture=True)
        self.assertTrue(fallback.plan.via_fallback)
        self.assertTrue(fallback.reply.startswith("```json\n{"))
        self.assertEqual(self.run_live(stream("max_turns"), capture=True).failure.kind, MAX_TURNS)
        killed = self.run_live(stream("api_key"), capture=True)
        self.assertEqual(killed.reply, "")   # no result event: nothing to show
        self.assertNotIn('"say"', repr(captured))   # the raw reply is never in a repr (logs)


class RunCliTests(Engine):
    """run_cli: the generic loop run_planner and web research share (its hooks, RunStop, answer)."""

    FIXTURES = ("success", "search", "api_key", "auth_error", "bash_tool", "fallback_json", "fallback_lines",
                "garbage", "limit", "max_turns", "mcp", "no_structured_with_tool", "overage", "schema_retries",
                "tool_use", "truncated")

    def cli_with(self, lines: list[str], **kwargs: object) -> st.RunResult:
        self.runner = FakeRunner(lines, clock=self.clock)
        return st.run_cli(self.runner, ARGV, "the prompt", env={"PATH": "x"}, cwd=Path("."), timeout_s=90.0,
                          clock=self.clock, now=lambda: NOW, **kwargs)  # type: ignore[arg-type]

    def test_run_cli_is_run_planner_on_every_fixture(self) -> None:
        for name in self.FIXTURES:
            for allow_search in (False, True):
                with self.subTest(name=name, allow_search=allow_search):
                    self.clock = FakeClock()
                    planner = self.run_with(stream(name), allow_search=allow_search)
                    self.clock = FakeClock()
                    generic = self.cli_with(stream(name), read=lambda event, init, a=allow_search: st.read_result(
                        event, init, allow_search=a, now=lambda: NOW))
                    self.assertEqual(generic, planner)
                    self.assertIsNone(generic.answer)

    def test_a_value_that_is_not_a_plan_is_the_answer(self) -> None:
        heard: list[object] = []

        def read(event, init):  # type: ignore[no-untyped-def]
            heard.append((event.get("type"), init.model))
            return {"answer": event["structured_output"]["say"]}

        result = self.cli_with(stream("success"), read=read)
        self.assertIsNone(result.failure)
        self.assertIsNone(result.plan)
        self.assertEqual(result.answer, {"answer": "Right. I've lined up moving Project sync to Friday at two, "
                                                   "and a short note to Ana."})
        self.assertEqual(heard, [("result", "claude-sonnet-4-5-20250929")])
        self.assertNotIn("Project sync", repr(result))   # the answer is never in a repr (logs)
        failed = self.cli_with(stream("success"), read=lambda event, init: st.failure(GARBLED, "shape"))
        self.assertEqual((failed.failure.kind, failed.answer), (GARBLED, None))

    def test_run_stop_from_an_event_check_kills_the_process(self) -> None:
        stop = st.failure(st.RESEARCH_CAP, "searches", "Jarvis stopped it")

        def event_check(event):  # type: ignore[no-untyped-def]
            if event.get("type") == "assistant":
                raise st.RunStop(stop)

        heard: list[tuple[str, object]] = []
        result = self.cli_with(stream("success"), read=lambda event, init: self.fail("no result is read"),
                               event_check=event_check, progress=lambda what, value: heard.append((what, value)))
        self.assertEqual(result.failure, stop)
        self.assertTrue(self.process().killed)
        self.assertTrue(self.process().closed)
        self.assertEqual(heard[-1], ("stopped", stop))
        self.assertEqual(result.outcome, "research_cap")

    def test_run_stop_and_guard_trip_from_the_init_check(self) -> None:
        stop = st.failure(GUARD, "no_web_search", "no search tool")

        def init_check(event):  # type: ignore[no-untyped-def]
            raise st.RunStop(stop)

        result = self.cli_with(stream("success"), read=lambda event, init: None, init_check=init_check)
        self.assertEqual((result.failure, result.init), (stop, None))
        self.assertTrue(self.process().killed)

        def tripping(event):  # type: ignore[no-untyped-def]
            raise GuardTrip("tools")

        result = self.cli_with(stream("success"), read=lambda event, init: None, init_check=tripping)
        self.assertEqual((result.failure.kind, result.failure.detail), (GUARD, "tools"))
        self.assertEqual(result.failure.message, st.MESSAGES[GUARD])

    def test_a_custom_init_check_lets_other_tools_through(self) -> None:
        lines = stream("success")
        init = json.loads(lines[0])
        init["tools"] = ["StructuredOutput", "WebSearch"]
        lines[0] = json.dumps(init)

        def lenient(event):  # type: ignore[no-untyped-def]
            return st.InitSummary("none", tuple(event["tools"]), 0, "m", "v", True)

        result = self.cli_with(lines, read=lambda event, init: "answer", init_check=lenient)
        self.assertEqual((result.failure, result.answer, result.init.tools),
                         (None, "answer", ("StructuredOutput", "WebSearch")))
        self.assertEqual(self.cli_with(lines, read=lambda event, init: "answer").failure.detail, "tools")


class WebRequestTests(Engine):
    WEB = {"say": "Let me look that up.", "question": "", "lines": [],
           "web_research": {"question": "museum opening hours\nsaturday", "why": "opening\u2028hours"}}

    def test_web_research_only_when_allowed(self) -> None:
        allowed = self.cli_with_web(self.WEB, allow_web=True)
        self.assertEqual(allowed.plan.web, st.WebRequest("museum opening hours saturday", "opening hours"))
        self.assertEqual(allowed.plan.lines, ())
        self.assertIsNone(self.cli_with_web(self.WEB, allow_web=False).plan.web)   # ignored, like gmail_search
        self.assertIsNone(self.run_with(plan_stream(self.WEB)).plan.web)           # run_planner's default

    def cli_with_web(self, plan: dict, *, allow_web: bool) -> st.RunResult:
        self.runner = FakeRunner(plan_stream(plan), clock=self.clock)
        return run_planner(self.runner, ARGV, "p", env={}, cwd=Path("."), timeout_s=90, allow_search=False,
                           allow_web=allow_web, clock=self.clock, now=lambda: NOW)

    def test_bad_web_research_shapes_are_garbled(self) -> None:
        for bad in ("museum", ["museum"], {"why": "x"},
                    {"question": 3, "why": "x"}, {"question": "q", "why": 3}, {"question": "q" * 201, "why": ""},
                    {"question": "q", "why": "w" * 201}):
            with self.subTest(bad=str(bad)[:30]):
                plan = dict(self.WEB, web_research=bad)
                self.assertEqual(self.cli_with_web(plan, allow_web=True).failure.kind, GARBLED)
                self.assertIsNone(self.cli_with_web(plan, allow_web=False).failure)
        missing_why = dict(self.WEB, web_research={"question": "museum hours"})
        self.assertEqual(self.cli_with_web(missing_why, allow_web=True).plan.web, st.WebRequest("museum hours", ""))
        null = dict(self.WEB, web_research=None)
        self.assertIsNone(self.cli_with_web(null, allow_web=True).plan.web)

    def test_an_empty_web_question_is_no_request_and_keeps_the_lines(self) -> None:
        # The schema allows "" (no minLength): an ordinary Ask must not turn GARBLED over it.
        for empty in ({"question": "", "why": "x"}, {"question": "  \n ", "why": ""}, {"question": "", "why": ""}):
            with self.subTest(empty=empty):
                plan = {"say": "Lined up.", "question": "", "lines": ["Todo: title=Call Ana | due=2026-10-10"],
                        "web_research": empty}
                result = self.cli_with_web(plan, allow_web=True)
                self.assertIsNone(result.failure)
                self.assertIsNone(result.plan.web)
                self.assertEqual(result.plan.lines, ("Todo: title=Call Ana | due=2026-10-10",))

    def test_both_requests_are_read(self) -> None:
        both = dict(self.WEB, gmail_search={"account": "work", "query": "from:ana", "why": "x"})
        self.runner = FakeRunner(plan_stream(both), clock=self.clock)
        result = run_planner(self.runner, ARGV, "p", env={}, cwd=Path("."), timeout_s=90, allow_search=True,
                             allow_web=True, clock=self.clock, now=lambda: NOW)
        self.assertIsNotNone(result.plan.search)
        self.assertIsNotNone(result.plan.web)   # the planner decides what to do with both

    def test_the_init_says_its_permission_mode(self) -> None:
        self.assertEqual(check_init(init_event()).permission_mode, "dontAsk")
        self.assertEqual(check_init(init_event(permissionMode="bad mode!")).permission_mode, "other")
        no_mode = {key: value for key, value in init_event().items() if key != "permissionMode"}
        self.assertEqual(check_init(no_mode).permission_mode, "")


class RememberTests(Engine):
    """A suggested note ("remember"): read only from a run that was offered it in its schema."""

    PLAN = {"say": "Noted the change.", "question": "", "lines": [],
            "remember": ["Ana Lima organizes\nthe weekly sync"]}

    def run_remember(self, plan: dict, *, allow_remember: bool) -> st.RunResult:
        self.runner = FakeRunner(plan_stream(plan), clock=self.clock)
        return run_planner(self.runner, ARGV, "p", env={}, cwd=Path("."), timeout_s=90, allow_search=False,
                           allow_remember=allow_remember, clock=self.clock, now=lambda: NOW)

    def test_read_only_when_allowed(self) -> None:
        allowed = self.run_remember(self.PLAN, allow_remember=True)
        self.assertEqual(allowed.plan.remember, ("Ana Lima organizes the weekly sync",))
        self.assertEqual(self.run_remember(self.PLAN, allow_remember=False).plan.remember, ())   # ignored
        self.assertEqual(self.run_with(plan_stream(self.PLAN)).plan.remember, ())               # the default
        for empty in ([], [""], ["  \n "], None):
            with self.subTest(empty=empty):
                self.assertEqual(self.run_remember(dict(self.PLAN, remember=empty), allow_remember=True).plan.remember,
                                 ())

    def test_bad_shapes_are_garbled(self) -> None:
        for bad in ("a note", ["one", "two"], [3], ["n" * 161], {"note": "x"}):
            with self.subTest(bad=str(bad)[:30]):
                plan = dict(self.PLAN, remember=bad)
                self.assertEqual(self.run_remember(plan, allow_remember=True).failure.kind, GARBLED)
                self.assertIsNone(self.run_remember(plan, allow_remember=False).failure)
        self.assertEqual(self.run_remember(dict(self.PLAN, remember=["n" * 160]), allow_remember=True).plan.remember,
                         ("n" * 160,))

    def test_the_fallback_reads_it_too(self) -> None:
        import json as _json

        text = _json.dumps(self.PLAN)
        self.assertEqual(st._fallback_plan(text, allow_search=False, allow_remember=True).remember,
                         ("Ana Lima organizes the weekly sync",))
        self.assertEqual(st._fallback_plan(text, allow_search=False).remember, ())


def api_retry(attempt: int, status: int | None = None) -> str:
    """What Claude Code says when it tries its server again."""
    return json.dumps({"type": "system", "subtype": "api_retry", "attempt": attempt, "max_retries": 10,
                       "retry_delay_ms": 500, "error_status": status, "error": "unknown"})


class UnreachableTests(Engine):
    """run_cli's early stop (``unreachable``: only Ask's own runs pass it)."""

    def run_until(self, lines: list[str], unreachable: object = None, *, down: bool = False) -> st.RunResult:
        self.asked: list[float] = []
        began = self.clock()

        def check() -> bool:
            self.asked.append(self.clock() - began)
            return down

        self.stuck = FakeProcess(lines, clock=self.clock, hang=True)
        runner = FakeRunner(self.stuck, clock=self.clock)
        result = run_planner(runner, ARGV, "the prompt", env={"PATH": "x"}, cwd=Path("."), timeout_s=30.0,
                             allow_search=False, clock=self.clock, now=lambda: NOW,
                             unreachable=check if unreachable is None else unreachable)
        self.took = self.clock() - began
        return result

    def lines(self, *after_init: str) -> list[str]:
        return [stream("success")[0], *after_init]

    def test_three_tries_with_no_answer_are_offline(self) -> None:
        result = self.run_until(self.lines(api_retry(1), api_retry(2), api_retry(3)))
        self.assertEqual((result.failure.kind, result.failure.detail), (st.OFFLINE, "api_retry"))
        self.assertEqual(result.failure.message, "Can't reach Claude; nothing was proposed")
        self.assertTrue(self.stuck.killed)
        self.assertLess(self.took, 1)

    def test_two_tries_are_left_to_claude_code(self) -> None:
        result = self.run_until(self.lines(api_retry(1), api_retry(2)), down=True)
        self.assertEqual((result.failure.kind, self.asked), (TIMEOUT, []))   # a try was reported: not asked

    def test_a_server_that_fails_five_times_is_busy(self) -> None:
        result = self.run_until(self.lines(*(api_retry(number, 529) for number in range(1, 5))))
        self.assertEqual(result.failure.kind, TIMEOUT)
        result = self.run_until(self.lines(*(api_retry(number, 503) for number in range(1, 6))))
        self.assertEqual((result.failure.kind, result.failure.detail), (st.SERVER_BUSY, "api_retry"))

    def test_a_sign_in_or_a_limit_is_left_to_claude_code(self) -> None:
        for status in (401, 429):
            result = self.run_until(self.lines(*(api_retry(number, status) for number in range(1, 9))), down=True)
            self.assertEqual(result.failure.kind, TIMEOUT, status)

    def test_nothing_at_all_and_no_server_stops_at_six_seconds(self) -> None:
        result = self.run_until(self.lines(), down=True)
        self.assertEqual((result.failure.kind, result.failure.detail), (st.OFFLINE, "unreachable"))
        self.assertTrue(2.0 <= self.asked[0] < 2.5, self.asked[0])
        self.assertTrue(6.0 <= self.took < 6.5, self.took)

    def test_nothing_at_all_but_a_server_waits(self) -> None:
        self.assertEqual(self.run_until(self.lines()).failure.kind, TIMEOUT)
        self.assertTrue(self.asked)

    def test_never_once_claude_answered(self) -> None:
        answered = self.lines(stream("success")[1], api_retry(3), api_retry(4))
        late = self.run_until(answered, down=True).failure
        self.assertEqual((late.kind, late.detail), (TIMEOUT, st.TIMEOUT_WORKING))
        self.assertEqual(self.asked, [])
        self.assertIsNone(self.run_until(stream("success"), down=True).failure)

    def test_never_stopped_when_this_pc_cant_answer(self) -> None:
        class NoBackup:
            def __call__(self) -> bool:
                return True

            def may_stop(self) -> bool:
                return False

        silent = self.run_until(self.lines(), NoBackup()).failure
        self.assertEqual((silent.kind, silent.detail), (TIMEOUT, "timeout"))
        good = stream("success")                       # Claude Code gets through at last: its answer counts
        self.assertIsNone(self.run_until([good[0], api_retry(1), api_retry(2), api_retry(3), *good[1:]],
                                         NoBackup()).failure)

    def test_a_slow_yes_from_this_pc_still_stops_the_run(self) -> None:
        test = self

        class Slow:                                     # Ollama says yes 3 s after it is first asked
            first: float | None = None

            def __call__(self) -> bool:
                return False

            def may_stop(self) -> bool:
                self.first = test.clock() if self.first is None else self.first
                return test.clock() - self.first >= wait

        wait = 3.0
        result = self.run_until(self.lines(api_retry(1), api_retry(2), api_retry(3)), Slow())
        self.assertEqual((result.failure.kind, result.failure.detail), (st.OFFLINE, "api_retry"))
        self.assertTrue(3.0 <= self.took < 3.5, self.took)
        wait = 10.0                                     # far too late to go by that try: Claude Code may be through
        late = self.run_until(self.lines(api_retry(1), api_retry(2), api_retry(3)), Slow())
        self.assertEqual(late.failure.kind, TIMEOUT)

    def test_without_it_a_run_is_as_before(self) -> None:
        self.stuck = FakeProcess(self.lines(api_retry(1), api_retry(2), api_retry(3)), clock=self.clock, hang=True)
        result = self.run_with(self.stuck, timeout_s=20.0)
        self.assertEqual(result.failure.kind, TIMEOUT)

    def test_a_check_that_raises_changes_nothing(self) -> None:
        def broken() -> bool:
            raise RuntimeError("no")

        self.assertEqual(self.run_until(self.lines(), broken).failure.kind, TIMEOUT)


class MessagesTests(unittest.TestCase):
    def test_every_kind_has_plain_words(self) -> None:
        for kind in st.FAILURE_KINDS:
            message = st.failure(kind).message
            self.assertTrue(message)
            self.assertNotIn("{", message)

    def test_reset_words_are_sanitized(self) -> None:
        nasty = "usage limit reached; resets 3pm <script>alert(1)</script>"
        found = st.classify_text(nasty, now=lambda: datetime(2026, 10, 7, 9, 0).astimezone())
        self.assertEqual(found.kind, LIMIT)
        self.assertNotIn("<", found.message)


if __name__ == "__main__":
    logging.basicConfig(level=logging.CRITICAL)
    unittest.main()
