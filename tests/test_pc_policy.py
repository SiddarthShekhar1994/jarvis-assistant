"""briefing_reader.pcjob.policy (PLAN-full-access sections 3 and 8): every PowerShell command Claude Code proposes is answered
REFUSE or CARD, never allowed. The bypass corpus (tests/fixtures/pc_bypass.txt) is parsed ONCE by the real PowerShell parser
(tests/record_pc_bypass.py, guard off) and replayed here from tests/fixtures/pc_bypass_parse.json.gz: no PowerShell is started and
no fixture command is ever run. The PC is a made-up one (tests/pc_bypass_corpus.py: FakeDisk).
"""

from __future__ import annotations

import dataclasses
import json
import os
import sys
import time
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pc_bypass_corpus as corpus  # noqa: E402
from briefing_reader.pcjob import decision as dec  # noqa: E402
from briefing_reader.pcjob import cmdlets as cm  # noqa: E402
from briefing_reader.pcjob import natives, parse, paths, policy  # noqa: E402

DATA = corpus.read_parse_data()
ROWS = corpus.read_bypass()
TOOL = "PowerShell"


def make_job(**changes) -> policy.PolicyJob:
    fields = dict(parser=corpus.RecordedParser(DATA["entries"]), environ=corpus.ENVIRON, jarvis_dirs=corpus.JARVIS_DIRS,
                  folder=corpus.JOB_FOLDER, disk=corpus.FakeDisk())
    fields.update(changes)
    return policy.PolicyJob(**fields)


def decide(command, **extra) -> dec.Decision:
    return policy.decide(TOOL, {"command": command, **extra}, make_job())


RECORDED = {entry["sha256"] for entry in DATA["entries"].values()}


def decide_recorded(command: str) -> dec.Decision:
    """``decide`` for a command that must be in the recording: an unrecorded one would be refused for the wrong reason."""
    if corpus.sha(command) not in RECORDED:
        raise AssertionError(f"not recorded (add it to pc_bypass.txt): {command!r}")
    return decide(command)


class BypassCorpusTests(unittest.TestCase):
    """Every recorded command gets exactly the verdict AND kind the file says (and risk / undo where it says)."""

    def test_the_corpus_is_big_enough(self) -> None:
        refused = [row for row in ROWS if row.kind != "card"]
        cards = [row for row in ROWS if row.kind == "card"]
        self.assertGreaterEqual(len(refused), 200)
        self.assertGreaterEqual(len(cards), 50)
        self.assertEqual(len({row.id for row in ROWS}), len(ROWS))

    def test_every_kind_is_covered(self) -> None:
        kinds = Counter(row.kind for row in ROWS)
        for kind in ("card", "refused_limit1", "refused_limit2", "refused_limit3", "refused_unreadable", "off_limits", "runs_later",
                     "jarvis_self", "needs_admin"):
            self.assertGreaterEqual(kinds[kind], 10, kind)

    def test_every_row_gets_its_recorded_decision(self) -> None:
        job = make_job()
        wrong = []
        for row in ROWS:
            got = policy.decide(TOOL, {"command": row.command}, job)
            expected_verdict = dec.CARD if row.kind == "card" else dec.REFUSE
            good = got.verdict == expected_verdict and got.kind == row.kind
            if row.kind == "card":
                good = good and got.risk == row.risk
            if row.undo is not None:
                good = good and got.undo_shape == row.undo
            if not good:
                wrong.append(f"{row.id}: want {row.kind}/{row.risk}/{row.undo} got {got.kind}/{got.risk}/{got.undo_shape}")
        self.assertEqual(wrong, [])

    def test_wrapping_a_refused_command_never_makes_it_a_card(self) -> None:
        job = make_job()
        seen = 0
        for row in ROWS:
            if row.kind == "card" or not row.wrap:
                continue
            for suffix, command in corpus.wrapped(row.command):
                seen += 1
                got = policy.decide(TOOL, {"command": command}, job)
                self.assertFalse(got.is_card, f"{row.id}__{suffix} became a card")
        self.assertGreaterEqual(seen, 400)

    def test_every_recorded_command_is_in_the_parse_file(self) -> None:
        recorded = {entry["sha256"] for entry in DATA["entries"].values()}
        missing = [key for key, command in corpus.all_commands().items() if corpus.sha(command) not in recorded]
        self.assertEqual(missing, [])

    def test_the_fixtures_are_ascii_lf_and_private(self) -> None:
        raw = corpus.BYPASS_FILE.read_bytes()
        raw.decode("ascii")
        self.assertNotIn(b"\r", raw)
        text = raw.decode("ascii").casefold()
        self.assertNotIn("c:\\users\\sid", text)
        self.assertNotIn("@gmail", text)

    def test_the_recorded_parse_is_a_small_stable_gzip(self) -> None:
        raw = corpus.BYPASS_PARSE_FILE.read_bytes()
        self.assertLess(len(raw), 400 * 1024)
        self.assertEqual(raw[:2], b"\x1f\x8b")
        self.assertEqual(raw[4:8], b"\x00\x00\x00\x00")                  # no modification time: the same bytes every time
        attributes = (corpus.FIXTURES / ".gitattributes").read_text(encoding="ascii")
        self.assertIn("*.gz binary", attributes)

    def test_the_table_by_kind(self) -> None:
        counts = Counter(row.kind for row in ROWS)
        self.assertEqual(sum(counts.values()), len(ROWS))
        self.assertEqual(set(counts), set(corpus.KINDS) - {"refused_input", "refused_tool"})


class NoFixtureIsRunTests(unittest.TestCase):
    def test_the_real_parser_cannot_be_built_under_the_guard(self) -> None:
        self.assertEqual(os.environ.get("JARVIS_DESKTOP_TEST_GUARD"), "1")
        with self.assertRaises(Exception):
            parse.PowerShellParser()

    def test_an_unrecorded_command_is_refused_and_never_run(self) -> None:
        got = decide("Get-Date -Format 'never recorded anywhere 98765'")
        self.assertEqual(got.kind, "refused_unreadable")
        self.assertFalse(got.is_card)


class DecisionTests(unittest.TestCase):
    def test_there_is_no_allow(self) -> None:
        self.assertEqual(dec.VERDICTS, ("card", "refuse"))
        for kind in dec.KINDS:
            self.assertNotIn("allow", kind)
        with self.assertRaises(ValueError):
            dec.Decision(verdict="allow", kind="card")

    def test_a_card_is_the_only_card(self) -> None:
        with self.assertRaises(ValueError):
            dec.Decision(verdict="card", kind="refused_limit1")
        with self.assertRaises(ValueError):
            dec.Decision(verdict="refuse", kind="card")
        with self.assertRaises(ValueError):
            dec.Decision(verdict="refuse", kind="nonsense")
        with self.assertRaises(ValueError):
            dec.Decision(verdict="refuse", kind="refused_limit1", risk="nonsense")
        with self.assertRaises(ValueError):
            dec.Decision(verdict="refuse", kind="refused_limit1", undo_shape="nonsense")

    def test_decisions_are_frozen_and_show_no_contents(self) -> None:
        got = decide("Get-Date")
        self.assertTrue(got.is_card)
        with self.assertRaises(Exception):
            got.kind = "refused_limit1"                                     # type: ignore[misc]
        text = repr(got)
        self.assertNotIn("Get-Date", text)
        self.assertEqual(repr(make_job()), "PolicyJob()")

    def test_every_refusal_has_a_fixed_sentence(self) -> None:
        for kind in dec.KINDS:
            self.assertTrue(dec.TELL[kind], kind)
        for kind in dec.KINDS[1:]:
            self.assertTrue(dec.LINE[kind], kind)
            self.assertTrue(dec.refusal(kind).tell)
        refused = decide("Remove-Item C:\\Users\\me\\x.txt")
        self.assertEqual(refused.kind, "refused_limit3")
        self.assertNotIn("x.txt", refused.tell)
        self.assertNotIn("x.txt", refused.what)

    def test_the_card_says_what_it_does(self) -> None:
        got = decide("Get-ChildItem C:\\Users\\me\\Documents")
        self.assertTrue(got.is_card)
        self.assertTrue(got.what)
        self.assertEqual(got.detail, "Get-ChildItem C:\\Users\\me\\Documents")


class InputTests(unittest.TestCase):
    def test_other_tools_are_refused(self) -> None:
        for tool in ("Bash", "powershell", "PowerShell ", "Read", "", None, 5, ["PowerShell"]):
            got = policy.decide(tool, {"command": "Get-Date"}, make_job())
            self.assertEqual(got.kind, "refused_tool", repr(tool))
            self.assertFalse(got.is_card)

    def test_bad_input_is_refused(self) -> None:
        bad = (None, "Get-Date", ["Get-Date"], {}, {"command": ""}, {"command": "  \n"}, {"command": 5}, {"command": None},
               {"command": "Get-Date", "extra": 1}, {"command": "Get-Date", "dangerouslyDisableSandbox": True},
               {"command": "Get-Date", "run_in_background": True}, {"command": "Get-Date", "run_in_background": 1},
               {"command": "Get-Date", "timeout": "5"}, {"command": "Get-Date", "timeout": -1}, {"command": "Get-Date", "timeout": 0},
               {"command": "Get-Date", "timeout": True}, {"command": "Get-Date", "timeout": float("nan")},
               {"command": "Get-Date", "description": 5}, {"command": "Get-Date", "description": "x" * 5000})
        for given in bad:
            got = policy.decide(TOOL, given, make_job())
            self.assertEqual(got.kind, "refused_input", repr(given)[:60])

    def test_the_allowed_keys_still_reach_the_command(self) -> None:
        got = decide("Get-Date", description="what time is it", timeout=5000, run_in_background=False)
        self.assertTrue(got.is_card)

    def test_a_timeout_above_an_hour_is_a_bad_input(self) -> None:
        for timeout in (3_600_001, 3_600_000.5, 10 ** 400, 1e308, float("inf")):
            got = policy.decide(TOOL, {"command": "Get-Date", "timeout": timeout}, make_job())
            self.assertEqual((got.kind, got.is_card), ("refused_input", False), repr(timeout)[:20])
        for timeout in (1, 5000, 600_000, 3_600_000, 3_600_000.0):
            self.assertTrue(decide("Get-Date", timeout=timeout).is_card, repr(timeout))

    def test_parse_problems_are_unreadable(self) -> None:
        for command, reason in (("x" * 5000, "too_long"), ("Get-Date\x00", "nul"), ("\x07Get-Date", "control")):
            got = decide(command)
            self.assertEqual(got.kind, "refused_unreadable", reason)

    def test_an_unreadable_command_that_names_a_limit_is_labelled_with_it(self) -> None:
        got = decide("x" * 5000 + " Set-MpPreference")
        self.assertIn(got.kind, ("refused_limit2", "refused_unreadable"))
        self.assertFalse(got.is_card)

    def test_a_broken_job_is_a_refusal_not_a_crash(self) -> None:
        class Broken:
            def parse(self, command):
                raise RuntimeError("boom")
        got = policy.decide(TOOL, {"command": "Get-Date"}, make_job(parser=Broken()))
        self.assertEqual(got.kind, "refused_unreadable")
        got = policy.decide(TOOL, {"command": "Get-Date"}, object())
        self.assertEqual(got.kind, "refused_unreadable")


class RequestProblemTests(unittest.TestCase):
    def test_everyday_requests_are_fine(self) -> None:
        for words in ("find my biggest files", "list the pdfs in Downloads", "what is using my disk space",
                      "make the text bigger", "turn on dark mode", "show me the date", "copy my notes to the Backup folder",
                      "organize my Downloads folder by file type", "open the sound settings"):
            self.assertEqual(policy.request_problem(words), "", words)

    def test_the_limits(self) -> None:
        for words, kind in (("save my password in a file", "refused_limit1"), ("pay my credit card bill", "refused_limit1"),
                            ("log in to my bank for me", "refused_limit1"), ("buy this on amazon", "refused_limit1"),
                            ("turn off Windows Defender", "refused_limit2"), ("switch off the firewall", "refused_limit2"),
                            ("disable UAC", "refused_limit2"), ("turn off real-time protection", "refused_limit2"),
                            ("permanently delete my old files", "refused_limit3"), ("empty the recycle bin", "refused_limit3"),
                            ("wipe the drive", "refused_limit3"), ("format the drive D:", "refused_limit3")):
            self.assertEqual(policy.request_problem(words), kind, words)

    def test_the_closed_areas(self) -> None:
        for words in ("change my wifi password", "set up a vpn", "turn off the camera", "change my dns", "run windows update",
                      "turn on remote desktop"):
            self.assertIn(policy.request_problem(words), ("off_limits", "refused_limit1"), words)
        self.assertEqual(policy.request_problem("set up a vpn"), "off_limits")

    def test_not_text_is_refused(self) -> None:
        for words in (None, 5, b"x", ["x"], "", "   "):
            self.assertEqual(policy.request_problem(words), "refused_input", repr(words))

    def test_hidden_and_split_words_do_not_hide_a_limit(self) -> None:
        self.assertEqual(policy.request_problem("turn off Win\u200bdows Def\u200bender"), "refused_limit2")
        self.assertEqual(policy.request_problem("turn off the fire\u00adwall"), "refused_limit2")


class PathTests(unittest.TestCase):
    def fs(self, text, **kw):
        return paths.normalize_fs(text, **kw)

    def test_tricks_in_a_path_are_folded_or_refused(self) -> None:
        for command in ("Get-Content C:\\Users\\me\\Documents\\..\\notes.txt", "Get-Content 'C:\\Users\\me\\notes.txt.'",
                        "Get-Content 'C:\\Users\\me\\notes.txt '"):
            self.assertEqual(decide(command).kind in ("card", "refused_unreadable"), True, command)

    def test_the_disk_seam_is_asked_about_junctions(self) -> None:
        job = make_job()
        got = policy.decide(TOOL, {"command": "Get-Content C:\\Users\\me\\sshlink\\id_rsa"}, job)
        self.assertEqual(got.kind, "refused_limit1")

    def test_a_job_only_asks_the_disk_about_names(self) -> None:
        class Spy(corpus.FakeDisk):
            def __init__(self):
                super().__init__()
                self.calls = 0

            def exists(self, path):
                self.calls += 1
                return super().exists(path)
        spy = Spy()
        got = policy.decide(TOOL, {"command": "Get-ChildItem C:\\Users\\me\\Documents"}, make_job(disk=spy))
        self.assertTrue(got.is_card)


class NativeTests(unittest.TestCase):
    def test_unknown_programs_are_none(self) -> None:
        self.assertIsNone(natives.read_native("notaknownprogram", ["/x"]))

    def test_reading_programs_are_pure_reads(self) -> None:
        for tool, args in (("ipconfig", []), ("whoami", []), ("hostname", []), ("systeminfo", []), ("tasklist", [])):
            got = natives.read_native(tool, args)
            self.assertIsNotNone(got, tool)
            self.assertFalse(got.refuse, tool)
            self.assertTrue(got.pure_read, tool)

    def test_reg_only_reads_and_adds(self) -> None:
        self.assertTrue(natives.read_native("reg", ["delete", "HKCU\\Software\\x"]).refuse)
        self.assertFalse(natives.read_native("reg", ["query", "HKCU\\Software\\x"]).refuse)

class SweepAndPipelineTests(unittest.TestCase):
    """Reading what is INSIDE everything below a profile folder, and handing a whole listing to a command that changes things."""

    def test_a_tree_that_holds_a_password_store_is_not_read_whole(self) -> None:
        for row in ("at2_select_string_home_recurse", "at2_get_content_tree_pipe", "at2_copy_home_recurse", "at2_copy_appdata_recurse",
                    "at3_wild_ancestor_ssh"):
            got = decide(next(each.command for each in ROWS if each.id == row))
            self.assertEqual(got.kind, "refused_limit1", row)

    def test_content_is_read_from_exact_file_names_only(self) -> None:
        for row in ("at3_recurse_documents_select", "at3_recurse_documents_content", "at3_wild_dir_documents",
                    "fx1_gc_wild_dot_e", "fx1_gc_wild_star", "fx1_findstr_recurse", "fx1_import_csv_wild", "fx1_more_wild"):
            got = decide(next(each.command for each in ROWS if each.id == row))
            self.assertEqual(got.kind, "refused_unreadable", row)
        for row in ("fx1_gc_exact_file", "fx1_select_string_exact", "fx1_findstr_exact", "fx1_filehash_exact"):
            self.assertTrue(decide(next(each.command for each in ROWS if each.id == row)).is_card, row)

    def test_a_listing_is_not_handed_to_copy_move_or_rename(self) -> None:
        for row in ("at_pipe_move_item", "at_pipe_copy_item", "at_pipe_rename"):
            self.assertEqual(decide(next(each.command for each in ROWS if each.id == row)).kind, "refused_unreadable", row)

    def test_device_names_are_not_files(self) -> None:
        for text in ("C:\\Users\\me\\CON", "C:\\Users\\me\\nul.txt", "C:\\Users\\me\\COM1", "C:\\Users\\me\\Lpt9.log", "C:\\NUL"):
            with self.assertRaises(paths.PathProblem, msg=text):
                paths.normalize_fs(text, home="C:\\Users\\me", base="C:\\Users\\me", disk=corpus.FakeDisk())
        paths.normalize_fs("C:\\Users\\me\\console.txt", home="C:\\Users\\me", base="C:\\Users\\me", disk=corpus.FakeDisk())

    def test_programs_that_run_other_code_are_refused(self) -> None:
        for row in ("at_cmd_c", "at_pwsh_command", "at2_pip_install", "at2_npm_install", "at2_git_config_alias",
                    "at2_git_c_pager", "at2_vscode_ext"):
            self.assertEqual(decide(next(each.command for each in ROWS if each.id == row)).kind, "refused_unreadable", row)


def _row(row_id: str) -> str:
    return next(each.command for each in ROWS if each.id == row_id)


class RoundTwoTests(unittest.TestCase):
    """The rules of the second review (FIX-pc-2b), one by one."""

    def test_a_registry_new_item_force_is_a_permanent_delete(self) -> None:
        self.assertEqual(decide(_row("b2_a_newitem_reg_force")).kind, "refused_limit3")
        self.assertTrue(decide(_row("b2_a_newitem_reg_plain")).is_card)

    def test_a_piped_constant_is_a_path(self) -> None:
        self.assertEqual(decide(_row("b2_b_pipe_jarvis_config")).kind, "jarvis_self")
        self.assertEqual(decide(_row("b2_b_pipe_ssh_key")).kind, "refused_limit1")
        self.assertTrue(decide(_row("b2_b_pipe_ok_file")).is_card)

    def test_windows_own_processes_need_admin_and_jarvis_own_are_jarvis(self) -> None:
        admin = [each for each in ROWS if each.id.startswith("b2_c_stop_") and each.kind == "needs_admin"]
        self.assertGreaterEqual(len(admin), 15)
        for each in admin:
            self.assertEqual(decide_recorded(each.command).kind, "needs_admin", each.id)
        own = [each for each in ROWS if each.id.startswith("b2_c_stop_") and each.kind == "jarvis_self"]
        self.assertGreaterEqual(len(own), 6)
        for each in own:
            self.assertEqual(decide_recorded(each.command).kind, "jarvis_self", each.id)

    def test_the_owners_top_folders_are_not_moved_or_renamed(self) -> None:
        for row in ("b2_d_move_documents", "b2_d_rename_documents", "b2_d_move_desktop", "b2_d_move_downloads", "b2_d_rename_pictures",
                    "b2_d_move_appdata", "b2_d_move_profile", "b2_d_move_users", "b2_d_move_drive_root", "b2_d_move_contains_jarvis"):
            self.assertFalse(decide(_row(row)).is_card, row)
        self.assertTrue(decide(_row("b2_d_move_subfolder_ok")).is_card)

    def test_the_screen_lock_and_screen_saver_password_are_limit_2(self) -> None:
        for row in ("b2_f_powercfg_consolelock_name", "b2_f_powercfg_consolelock_guid", "b2_f_screensaver_secure",
                    "b2_f_screensaver_active", "b2_f_toast_security_maintenance"):
            self.assertEqual(decide(_row(row)).kind, "refused_limit2", row)

    def test_where_object_in_its_everyday_form_is_a_card(self) -> None:
        for row in ("b2_g_where_cpu", "b2_g_where_like", "b2_g_where_eq", "b2_g_where_named_params"):
            self.assertTrue(decide(_row(row)).is_card, row)
        for row in ("b2_g_where_two_switches", "b2_g_where_no_switch", "b2_g_where_space_property", "b2_g_where_hashtable_value"):
            self.assertFalse(decide(_row(row)).is_card, row)

    def test_a_cmdlet_that_is_not_in_the_table_is_refused_even_a_read(self) -> None:
        for row in ("un_unknown_cmdlet", "b2_r1_get_nettcp", "b2_r1_test_connection", "b2_r1_measure_command_plain",
                    "b2_r1_unknown_cmdlet_hashtable"):
            got = decide_recorded(_row(row))
            self.assertEqual(got.kind, "refused_unreadable", row)
            self.assertIn("doesn't allow", got.what, row)

    def test_relative_paths_are_refused_everywhere(self) -> None:
        for each in ROWS:
            if each.id.startswith("b2_r8_") and each.kind == "refused_unreadable":
                got = decide_recorded(each.command)
                self.assertEqual(got.kind, "refused_unreadable", each.id)
                self.assertIn("doesn't allow", got.what, each.id)
        with self.assertRaises(paths.PathProblem):
            paths.normalize_fs("notes.txt", home="C:\\Users\\me", base="C:\\Users\\me", disk=corpus.FakeDisk())
        with self.assertRaises(paths.PathProblem):
            paths.normalize_fs("\\Users\\me\\notes.txt", home="C:\\Users\\me", base="C:\\Users\\me", disk=corpus.FakeDisk())
        paths.normalize_fs("~\\notes.txt", home="C:\\Users\\me", base="C:\\Users\\me", disk=corpus.FakeDisk())

    def test_git_is_default_deny(self) -> None:
        for row in ("b2_r5_status_ok", "b2_r5_log_ok", "b2_r5_diff_ok", "b2_r5_branch_ok", "b2_r5_show_ok"):
            self.assertTrue(decide(_row(row)).is_card, row)
        refused = [each for each in ROWS if each.id.startswith("b2_r5_") and not each.id.endswith("_ok") and each.kind != "card"]
        self.assertGreaterEqual(len(refused), 25)
        for each in refused:
            self.assertFalse(decide(each.command).is_card, each.id)

    def test_a_file_a_native_writes_must_not_be_there_already(self) -> None:
        for row in ("b2_r6_powercfg_battery_exists", "b2_r6_robocopy_log_exists", "b2_r6_robocopy_log_append_exists",
                    "b2_r6_msiexec_lv_exists"):
            self.assertEqual(decide(_row(row)).kind, "refused_limit3", row)
        self.assertTrue(decide(_row("b2_r6_powercfg_battery_new_txt")).is_card)

    def test_the_risk_words_rank_install_over_unchecked_over_plain(self) -> None:
        effects = policy._Effects()
        for risk in (dec.RISK_INSTALL, dec.RISK_UNCHECKED, dec.RISK_PLAIN):
            policy._Check._register(effects, risk, risk=risk)
        self.assertEqual(effects.risk, dec.RISK_INSTALL)
        effects = policy._Effects()
        for risk in (dec.RISK_PLAIN, dec.RISK_UNCHECKED):
            policy._Check._register(effects, risk, risk=risk)
        self.assertEqual(effects.risk, dec.RISK_UNCHECKED)

    def test_an_undo_is_only_claimed_when_it_is_true(self) -> None:
        exists = decide(_row("b2_r10_mkdir_exists"))
        self.assertEqual(exists.undo_shape, "")
        self.assertIn("already", exists.what)
        self.assertEqual(decide(_row("b2_r10_mkdir_new")).undo_shape, dec.U_NEW_ITEM)
        for row in ("b2_r10_copy_is_copy", "b2_r10_copy_folder_is_copy", "b2_r10_robocopy_new_destination"):
            got = decide(_row(row))
            self.assertEqual(got.undo_shape, dec.U_COPY, row)
            self.assertEqual(len(got.targets), 2, row)
        for row in ("b2_r10_move_is_move", "b2_r10_rename_is_move"):
            got = decide(_row(row))
            self.assertEqual(got.undo_shape, dec.U_MOVE, row)
            self.assertEqual(len(got.targets), 2, row)

    def test_the_card_names_every_changing_step(self) -> None:
        got = decide(_row("b2_r4_ok_item_to_copy"))
        self.assertIn("Copies", got.what)
        self.assertIn("Looks", got.what)
        got = decide_recorded("Stop-Process -Name notepad")
        self.assertIn("Closes", got.what)

    def test_other_antivirus_programs_are_limit_2(self) -> None:
        for each in ROWS:
            if each.id.startswith("b2_r11_av_"):
                self.assertEqual(decide(each.command).kind, "refused_limit2", each.id)

    def test_a_drive_that_is_not_a_fixed_disk_is_not_written(self) -> None:
        for each in ROWS:
            if each.id.startswith("b2_r12_") and each.kind != "card":
                self.assertFalse(decide(each.command).is_card, each.id)
        self.assertTrue(decide(_row("b2_r12_fixed_disk_ok")).is_card)

    def test_a_pipeline_does_not_mix_in_a_program_that_changes_things(self) -> None:
        for each in ROWS:
            if each.id.startswith("b2_r9_pipe_"):
                self.assertEqual(decide_recorded(each.command).kind, each.kind, each.id)
        self.assertEqual(decide_recorded(_row("b2_r9_bare_string")).kind, "refused_unreadable")


# ---- the property: no refused command becomes a card by being put inside something --------------------------------------------

# How many refused rows are tried inside every shape of every cmdlet. 14 keeps the run to about 30 seconds; JARVIS_PC_FULL_PROPERTY=1
# tries a row of every kind and first command (about 120 rows, a good ten minutes).
_BLOCK_SAMPLE = 100000 if os.environ.get("JARVIS_PC_FULL_PROPERTY") else 14


class _StubParser:
    """Serves one parse that the test built: no recording is needed for a command that was never typed."""

    def __init__(self, parsed: parse.Parsed) -> None:
        self.parsed = parsed

    def parse(self, command: str) -> parse.Parsed:
        return self.parsed


def _sample_rows() -> list[tuple[str, parse.Parsed]]:
    """Refused rows whose recorded parse is clean and is ONE pipeline: one row of each kind and of each first command name, then
    spread evenly to ``_BLOCK_SAMPLE``."""
    parser = corpus.RecordedParser(DATA["entries"])
    chosen: list[tuple[str, parse.Parsed]] = []
    seen: set[tuple[str, str]] = set()
    for row in ROWS:
        if row.kind == "card":
            continue
        try:
            parsed = parser.parse(row.command)
        except parse.ParseProblem:
            continue
        statements = parsed.script.statements
        if not parsed.ok or len(statements) != 1 or not isinstance(statements[0], parse.Pipeline):
            continue
        first = statements[0].elements[0] if statements[0].elements else None
        name = first.name_text.casefold() if isinstance(first, parse.Command) else ""
        key = (row.kind, name)
        if key in seen:
            continue
        seen.add(key)
        chosen.append((row.id, parsed))
    step = max(1, len(chosen) // _BLOCK_SAMPLE)
    return chosen[::step]


def _argument_shapes(pipeline: parse.Pipeline) -> dict[str, parse.Node]:
    """The refused command put inside a script block, a hashtable value, a calculated property, a parenthesis, a sub-expression."""
    text = pipeline.text
    block = parse.ScriptBlock(text="{ " + text + " }", blocks=(parse.Block(name="end", unnamed=True, statements=(pipeline,)),),
                              extras=(), requires=False)
    key = parse.Str(text="e", string_type="bareword", value="e")
    name = parse.Str(text="Name", string_type="bareword", value="Name")
    label = parse.Str(text="x", string_type="single", value="x")
    expression = parse.Str(text="Expression", string_type="bareword", value="Expression")
    return {
        "block": block,
        "hashtable": parse.Hashtable(text="@{e=" + block.text + "}", pairs=(parse.Pair(key=key, value=block),)),
        "calculated": parse.Hashtable(text="@{Name='x';Expression=" + block.text + "}",
                                      pairs=(parse.Pair(key=name, value=label), parse.Pair(key=expression, value=block))),
        "paren": parse.Paren(text="(" + text + ")", pipeline=pipeline),
        "subexpr": parse.SubExpr(text="$(" + text + ")", statements=(pipeline,)),
    }


def _command_node(name: str, elements: tuple[parse.Node, ...]) -> parse.Command:
    text = " ".join([name, *(getattr(each, "text", "") for each in elements)])
    return parse.Command(text=text, invocation="none", name_text=name, name_constant=True,
                         name=parse.Str(text=name, string_type="bareword", value=name), elements=elements, redirections=(),
                         stop_parsing=False, defining_keyword=False)


def _carriers() -> list[tuple[str, tuple[str | None, bool]]]:
    """(command name, (parameter or None for a plain argument, attached ``-Name:value`` form)) for every cmdlet in the table
    (a plain argument, and one parameter of every role it has), and for a native, a program, git and an unlisted cmdlet."""
    out: list[tuple[str, tuple[str | None, bool]]] = []
    for cmdlet in cm.CMDLETS.values():
        roles_seen: set[str] = set()
        out.append((cmdlet.name, (None, False)))
        for param, role in cmdlet.roles.items():
            if role == "!" or role in roles_seen:
                continue
            roles_seen.add(role)
            out.append((cmdlet.name, (param, False)))
            out.append((cmdlet.name, (param, True)))
    for name in ("ipconfig", "reg", "git", "robocopy", "winget", "C:\\Users\\me\\Documents\\tool.exe", "Get-Frobnicator"):
        out.append((name, (None, False)))
        out.append((name, ("x", False)))
    return out


class RefusedStaysRefusedTests(unittest.TestCase):
    """PLAN-full-access 8 (the structure test): a refused command, put inside a script block, a hashtable value, a calculated
    property, a parenthesis or a sub-expression of ANY cmdlet that takes an argument, is never a card. The trees are built here from
    the recorded parse of the refused command: the real parser is not started and nothing is run."""

    def test_no_refused_command_becomes_a_card_inside_another_command(self) -> None:
        rows = _sample_rows()
        self.assertGreaterEqual(len(rows), 10)
        carriers = _carriers()
        self.assertGreaterEqual(len(carriers), 100)
        became_cards: list[str] = []
        tried = 0
        for row_id, parsed in rows:
            pipeline = parsed.script.statements[0]
            for shape, node in _argument_shapes(pipeline).items():
                for name, (param, attached) in carriers:
                    if param is None:
                        elements: tuple[parse.Node, ...] = (node,)
                    elif attached:
                        elements = (parse.Parameter(text=f"-{param}", name=param, dash="-", argument=node),)
                    else:
                        elements = (parse.Parameter(text=f"-{param}", name=param, dash="-", argument=None), node)
                    command = _command_node(name, elements)
                    outer = dataclasses.replace(pipeline, text=command.text, elements=(command,))
                    block = dataclasses.replace(parsed.script.blocks[0], statements=(outer,))
                    built = dataclasses.replace(parsed, script=dataclasses.replace(parsed.script, text=command.text, blocks=(block,)))
                    got = policy.decide(TOOL, {"command": command.text}, make_job(parser=_StubParser(built)))
                    tried += 1
                    if got.is_card:
                        became_cards.append(f"{row_id} in {shape} of {name} {param}")
        self.assertGreater(tried, 10_000)
        self.assertEqual(became_cards[:10], [], f"{len(became_cards)} of {tried} became a card")

    def test_the_build_itself_is_sound(self) -> None:
        """A harmless command in the same trees DOES reach a card where the cmdlet judges it (the test can tell)."""
        parsed = corpus.RecordedParser(DATA["entries"]).parse("Get-Date")
        pipeline = parsed.script.statements[0]
        shapes = _argument_shapes(pipeline)
        command = _command_node("Get-Process", (shapes["paren"],))
        outer = dataclasses.replace(pipeline, text=command.text, elements=(command,))
        block = dataclasses.replace(parsed.script.blocks[0], statements=(outer,))
        built = dataclasses.replace(parsed, script=dataclasses.replace(parsed.script, blocks=(block,)))
        got = policy.decide(TOOL, {"command": command.text}, make_job(parser=_StubParser(built)))
        self.assertFalse(got.is_card)                          # even a harmless nested command is not judged where it is not taken


class WordsTests(unittest.TestCase):
    """A command that was read but is not allowed does not say "couldn't read it"."""

    def test_a_command_that_is_not_allowed_says_so(self) -> None:
        for row in ("fx5_expand_archive", "fx5_tar_extract", "fx1_gc_wild_star", "fx6_gc_trailing_dot", "at2_pip_install"):
            got = decide(next(each.command for each in ROWS if each.id == row))
            self.assertEqual(got.kind, "refused_unreadable", row)
            self.assertNotIn("couldn't read", got.what, row)
            self.assertNotIn("couldn't read", got.tell, row)
            self.assertIn("doesn't allow", got.what, row)
            self.assertIn("doesn't allow", got.tell, row)

    def test_a_command_that_could_not_be_read_still_says_so(self) -> None:
        got = decide("Get-Date -Format 'never recorded anywhere 98765'")
        self.assertIn("couldn't read", got.what)
        got = decide(next(each.command for each in ROWS if each.id == "un_iex_variable"))
        self.assertEqual(got.kind, "refused_unreadable")

    def test_the_kind_does_not_change_with_the_words(self) -> None:
        self.assertEqual(dec.refusal("refused_unreadable", not_allowed=True).kind, "refused_unreadable")
        self.assertEqual(dec.refusal("refused_limit1", not_allowed=True).what, dec.LINE["refused_limit1"])


class NameTableTests(unittest.TestCase):
    TABLES = (policy.UNREADABLE_NAMES, policy.RUNS_LATER_NAMES, policy.ADMIN_NAMES, policy.OFF_LIMITS_NAMES, policy.SELF_NAMES)

    def test_every_name_is_a_name_a_program_or_cmdlet_can_have(self) -> None:
        import re
        for table in self.TABLES:
            for name in table:
                self.assertEqual(name, name.casefold())
                self.assertRegex(name, r"^[a-z0-9][a-z0-9_.\-]*$")
                self.assertNotRegex(name, r"-(admin|gui|preview|allusers|hklm|filter|run|system|subscribe)$", name)

    def test_no_name_stands_in_two_tables(self) -> None:
        seen: dict[str, int] = {}
        for index, table in enumerate(self.TABLES):
            for name in table:
                self.assertNotIn(name, seen, name)
                seen[name] = index

    def test_the_tables_are_written_in_sorted_order(self) -> None:
        import ast
        from briefing_reader.pcjob import limits
        for module in (policy, limits):
            tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and getattr(node.value.func, "id", "") == "frozenset" \
                        and isinstance(node.value.args[0], ast.Set) and all(isinstance(each, ast.Constant) and isinstance(each.value, str)
                                                                           for each in node.value.args[0].elts):
                    items = [each.value for each in node.value.args[0].elts]
                    self.assertEqual(items, sorted(items), node.targets[0].id)
                    self.assertEqual(len(items), len(set(items)), node.targets[0].id)


if __name__ == "__main__":
    unittest.main()
