"""Less friction B1: the agent web firewall remembers a site (agent.sites, agent.firewall, agent_feed, the Approvals list).

The firewall's amber card asked about 26 times in 8 tasks. The ones that asked only WHERE (an address not seen, nothing
private in it) now offer "Allow this site" (the rest of this task) and "Always allow this site" (every task, listed in
Approvals > "What I do on my own" with Stop). A card about WHAT goes out (a hit of the private words, a search, an address
or a question that reads like data, a declined call) never offers it and is never skipped by it. Fakes throughout: the
firewall on its own, a whole run on the real endpoint with FakeBrowser, and the app (offscreen) with its feed and Approvals
screen. Every value is invented; files go only to temporary folders.
"""

from __future__ import annotations

import json
import logging
import tempfile
import threading
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QApplication

from briefing_reader import approvals_view, config
from briefing_reader.agent import drive, policy, sites, tools, web
from briefing_reader.agent import firewall as fw
from briefing_reader.agent import runner as ar
from briefing_reader.agent.drive import DEFAULT_MAX_ACTIONS, DEFAULT_MAX_PAGES, DEFAULT_MAX_SENDS
from briefing_reader.agent.firewall import WebFirewall
from briefing_reader.agent.sites import SiteAllowances, site_of, sites_on
from tests import agent_fakes
from tests import test_agent_feed, test_agent_firewall
from tests.agent_fakes import FakeBrowser, FakeEngine, FakePage
from tests.test_agent_app import SUMMARY, WEB_TIMING
from tests.test_agent_firewall import FETCH, GOAL, OPEN, PRIVATE, SEARCH
from tests.ui_fakes import fonts, settle, wait_for

_app: QApplication | None = None
A = "https://www.example.org/laptops"            # the first address of a site, not seen
B = "https://docs.example.org/prices?id=7"       # the same site: another host, another page
C = "https://www.other-site.net/reviews"         # another site
SITE = "example.org"


def setUpModule() -> None:
    agent_fakes.take_done_at_its_word()
    global _app
    _app = QApplication.instance() or QApplication(["test_agent_sites", "-platform", "offscreen"])
    fonts()


def wait_until(predicate: Callable[[], Any], timeout: float = 10.0) -> bool:
    ended = threading.Event()
    for _ in range(int(timeout / 0.02)):
        if predicate():
            return True
        ended.wait(0.02)
    return bool(predicate())


def from_jarvis(engine: FakeEngine) -> str:
    """The next message that is Jarvis's own (what came of the click), whatever the owner typed meanwhile."""
    while True:
        message = engine.wait_message()
        if message.startswith("Jarvis:"):
            return message
        engine.end_turn("Noted.")                 # (his typed words: the run is idle again when the click comes)


class SiteOfTests(unittest.TestCase):
    def test_the_site_a_host_belongs_to(self) -> None:
        for host, site in (("example.org", "example.org"), ("www.example.org", "example.org"),
                           ("a.b.docs.example.org", "example.org"), ("WWW.Example.ORG.", "example.org"),
                           ("www.example.co.uk", "example.co.uk"), ("shop.example.com.au", "example.com.au"),
                           ("someone.github.io", "someone.github.io"), ("docs.someone.github.io", "someone.github.io"),
                           ("example.net", "example.net")):
            with self.subTest(host=host):
                self.assertEqual(site_of(host), site)

    def test_what_is_no_site(self) -> None:
        for host in ("", "localhost", ".", None, 5, "caf\N{LATIN SMALL LETTER E WITH ACUTE}.org", "a b.org", "-a.org"):
            with self.subTest(host=host):
                self.assertEqual(site_of(host), "")

    def test_two_hosts_of_one_site_are_one_and_two_sites_are_two(self) -> None:
        self.assertEqual(site_of("sub.example.org"), site_of("example.org"))
        self.assertNotEqual(site_of("example.org"), site_of("example.net"))
        self.assertNotEqual(site_of("one.github.io"), site_of("two.github.io"))
        self.assertNotEqual(site_of("notexample.org"), site_of("example.org"))


class SwitchTests(unittest.TestCase):
    def test_the_switch_is_on_by_default_and_follows_the_master_switch(self) -> None:
        self.assertTrue(config.AutonomyConfig().web_sites)
        self.assertTrue(sites_on(object()))                                    # a stub config: the defaults
        cfg = type("Cfg", (), {})()
        cfg.autonomy = config.AutonomyConfig()
        self.assertTrue(sites_on(cfg))
        cfg.autonomy = config.AutonomyConfig(web_sites=False)
        self.assertFalse(sites_on(cfg))
        cfg.autonomy = config.AutonomyConfig(enabled=False)
        self.assertFalse(sites_on(cfg))

    def test_the_table_reads_it(self) -> None:
        self.assertFalse(config._parse_autonomy({"autonomy": {"web_sites": False}}).web_sites)    # noqa: SLF001
        self.assertTrue(config._parse_autonomy({}).web_sites)                                     # noqa: SLF001


class BudgetTests(unittest.TestCase):
    def test_the_bigger_defaults_and_the_same_ranges(self) -> None:
        agent = config.AgentConfig()
        self.assertEqual((agent.max_turns, agent.max_minutes, agent.max_pages, agent.max_actions, agent.max_sends),
                         (150, 45, 80, 300, 5))
        self.assertEqual((DEFAULT_MAX_PAGES, DEFAULT_MAX_ACTIONS, DEFAULT_MAX_SENDS), (80, 300, 5))
        self.assertEqual(config.AGENT_RANGES, {"max_turns": (5, 1000), "max_minutes": (1, 240), "tasks_per_day": (1, 200),
                                               "max_pages": (5, 400), "max_actions": (10, 1000), "max_sends": (1, 50)})
        for name in ("max_turns", "max_minutes", "max_pages", "max_actions", "max_sends"):
            low, high = config.AGENT_RANGES[name]
            self.assertTrue(low <= getattr(agent, name) <= high, name)

    def test_the_budget_and_the_caps_start_from_them(self) -> None:
        agent = config.AgentConfig()
        now = [0.0]
        budget = policy.Budget(agent.max_turns, agent.max_minutes, lambda: now[0])
        for number in range(150):
            budget.turn(number)
        self.assertEqual(budget.reached(), "")
        budget.turn(150)
        self.assertEqual(budget.reached(), policy.BUDGET_TURNS)
        timed = policy.Budget(agent.max_turns, agent.max_minutes, lambda: now[0])
        now[0] = 45 * 60 - 1
        self.assertEqual(timed.reached(), "")
        now[0] = 45 * 60 + 1
        self.assertEqual(timed.reached(), policy.BUDGET_MINUTES)
        caps = policy.drive_caps(object())                    # nothing set: the defaults
        self.assertEqual((caps._step[drive.CAP_PAGES], caps._step[drive.CAP_ACTIONS],     # noqa: SLF001
                          caps._step[drive.CAP_SENDS]), (80, 300, 5))


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_a_site_is_kept_across_a_restart_in_an_ascii_lf_file(self) -> None:
        store = SiteAllowances(self.dir)
        self.assertEqual(store.listed(), [])
        self.assertTrue(store.add(SITE))
        self.assertTrue(store.add("example.co.uk"))
        self.assertTrue(store.add(SITE))                                   # again: nothing changes
        again = SiteAllowances(self.dir)
        self.assertEqual(again.listed(), [SITE, "example.co.uk"])
        self.assertTrue(again.allowed(SITE))
        self.assertFalse(again.allowed("example.net"))
        raw = (self.dir / sites.FILE).read_bytes()
        raw.decode("ascii")
        self.assertNotIn(b"\r", raw)
        self.assertEqual(json.loads(raw)["version"], 1)
        self.assertEqual([path.name for path in self.dir.iterdir()], [sites.FILE])       # no part file left

    def test_stop_takes_it_out_for_good(self) -> None:
        store = SiteAllowances(self.dir)
        store.add(SITE)
        self.assertTrue(store.revoke(SITE))
        self.assertFalse(store.revoke(SITE))
        self.assertFalse(store.allowed(SITE))
        self.assertEqual(SiteAllowances(self.dir).listed(), [])

    def test_only_a_site_is_kept(self) -> None:
        store = SiteAllowances(self.dir)
        for name in ("", "www.example.org", "localhost", "a b.org"):
            with self.subTest(name=name):
                self.assertFalse(store.add(name))
        self.assertEqual(store.listed(), [])

    def test_the_list_is_capped(self) -> None:
        store = SiteAllowances(self.dir)
        for number in range(sites.MAX_SITES):
            self.assertTrue(store.add(f"ex{number}.org"))
        self.assertFalse(store.add("onemore.net"))
        self.assertEqual(len(store.listed()), sites.MAX_SITES)

    def test_a_bad_file_is_ignored_and_a_foreign_one_too(self) -> None:
        path = self.dir / sites.FILE
        for text in ("not json", "[]", json.dumps({"version": 2, "sites": {SITE: {"at": ""}}}),
                     json.dumps({"version": 1, "sites": []})):
            with self.subTest(text=text):
                path.write_text(text, encoding="ascii")
                with self.assertLogs(sites.logger, level="WARNING"):
                    self.assertEqual(SiteAllowances(self.dir).listed(), [])
        path.write_text(json.dumps({"version": 1, "sites": {SITE: {"at": "x"}, "www.example.net": {}, "ok.net": 5}}),
                        encoding="ascii")
        self.assertEqual(SiteAllowances(self.dir).listed(), [SITE])         # a host that is no site, or no entry: skipped

    def test_no_folder_is_a_store_that_keeps_for_this_run_only(self) -> None:
        store = SiteAllowances(None)
        self.assertTrue(store.add(SITE))
        self.assertEqual(store.listed(), [SITE])
        self.assertFalse(store.revoke("other.net"))

    def test_logs_hold_a_hash_never_the_site(self) -> None:
        store = SiteAllowances(self.dir)
        with self.assertLogs(sites.logger, level="INFO") as logs:
            store.add(SITE)
            store.revoke(SITE)
        text = "\n".join(logs.output)
        self.assertNotIn("example", text)
        self.assertIn(sites.site_hash(SITE), text)


class CheckCase(unittest.TestCase):
    """WebFirewall.check on its own, with a run's ask that records, a store in a temporary folder, and a private run."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.store = SiteAllowances(self.dir)
        self.asked: list[tuple[str, tuple[str, ...]]] = []
        self.answers: list[Callable[[Any], None]] = []
        self.wall = self.new_task()

    def new_task(self, store: Any = "same", private: bool = True) -> WebFirewall:
        """A new task's firewall (own address book, own task allowances), sharing the store."""
        wall = WebFirewall(web.AddressBook(), sites=self.store if store == "same" else store)
        wall.attach(self.ask)
        wall.owner_said(GOAL)
        if private:
            wall.note_private()
            wall.taint.add(PRIVATE)
        return wall

    def ask(self, text: str, choices: tuple[str, ...], on_answer: Callable[[Any], None]) -> bool:
        self.asked.append((text, choices))
        self.answers.append(on_answer)
        return True

    def card(self, wall: WebFirewall, tool: Any, **args: Any) -> Any:
        """Check the call; when a card came, its choices (None: the call may go, no card)."""
        before = len(self.asked)
        result = wall.check(tool, args)
        if result is None:
            self.assertEqual(len(self.asked), before)
            return None
        self.assertEqual(result.code, fw.WAITING)
        self.assertEqual(len(self.asked), before + 1)
        return self.asked[-1][1]


class ThisTaskTests(CheckCase):
    def test_the_card_that_asks_only_where_offers_the_site(self) -> None:
        self.assertEqual(self.card(self.wall, OPEN, url=A), fw.WEB_SITE_CHOICES)
        self.assertEqual(fw.WEB_SITE_CHOICES, ("Allow this site", "Don't", "Always allow this site"))
        self.assertEqual(self.asked[0][0], f"Jarvis wants to open {A}")           # its words are what they were

    def test_the_same_site_twice_in_a_task_is_one_card(self) -> None:
        self.assertEqual(self.card(self.wall, OPEN, url=A), fw.WEB_SITE_CHOICES)
        self.answers[0](fw.WEB_ALLOW_SITE)
        self.assertIsNone(self.card(self.wall, OPEN, url=A))                      # that call
        for address in (A + "/more", B, "https://example.org/x", "https://a.b.example.org/y?z=1"):
            with self.subTest(address=address):
                self.assertIsNone(self.card(self.wall, OPEN, url=address))        # the site: no card
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.wall.cards, 1)
        self.assertEqual(self.store.listed(), [])                                 # for this task only

    def test_a_different_site_still_asks(self) -> None:
        self.card(self.wall, OPEN, url=A)
        self.answers[0](fw.WEB_ALLOW_SITE)
        self.assertEqual(self.card(self.wall, OPEN, url=C), fw.WEB_SITE_CHOICES)
        self.assertEqual(self.card(self.new_task(), OPEN, url=B), fw.WEB_SITE_CHOICES)      # and another task asks again

    def test_a_plain_allow_is_one_call_as_before(self) -> None:
        self.card(self.wall, OPEN, url=A)
        self.answers[0](True)
        self.assertIsNone(self.card(self.wall, OPEN, url=A))
        self.assertEqual(self.card(self.wall, OPEN, url=B), fw.WEB_SITE_CHOICES)           # no site was kept

    def test_don_t_is_a_refusal_and_a_later_site_allowance_does_not_bring_it_back(self) -> None:
        self.card(self.wall, OPEN, url=A)
        self.answers[0](False)
        self.assertEqual(self.wall.check(OPEN, {"url": A}).code, fw.DECLINED)
        self.card(self.wall, OPEN, url=B)
        self.answers[1](fw.WEB_ALLOW_SITE)
        self.assertIsNone(self.card(self.wall, OPEN, url=B))
        self.assertEqual(self.wall.check(OPEN, {"url": A}).code, fw.DECLINED)             # still no
        self.assertEqual(self.wall.check(OPEN, {"url": A + "/"}).code, fw.DECLINED)       # in any form


class AlwaysTests(CheckCase):
    def test_always_lets_a_new_task_pass_the_site_with_no_card(self) -> None:
        self.card(self.wall, OPEN, url=A)
        self.answers[0](fw.WEB_ALWAYS_SITE)
        self.assertEqual(self.store.listed(), [SITE])
        self.assertIsNone(self.card(self.wall, OPEN, url=A))
        self.assertIsNone(self.card(self.wall, OPEN, url=B))                              # this task too
        later = self.new_task()
        self.assertIsNone(self.card(later, OPEN, url=B))
        self.assertIsNone(self.card(later, OPEN, url="https://www.example.org/third"))
        self.assertEqual(self.card(later, OPEN, url=C), fw.WEB_SITE_CHOICES)              # another site: asks

    def test_a_restart_keeps_it(self) -> None:
        self.card(self.wall, OPEN, url=A)
        self.answers[0](fw.WEB_ALWAYS_SITE)
        self.store = SiteAllowances(self.dir)                                              # the app starts again
        self.assertIsNone(self.card(self.new_task(), OPEN, url=B))

    def test_stop_makes_it_ask_again_at_once_even_in_the_task_that_made_it(self) -> None:
        self.card(self.wall, OPEN, url=A)
        self.answers[0](fw.WEB_ALWAYS_SITE)
        self.assertIsNone(self.card(self.wall, OPEN, url=B))
        self.assertTrue(self.store.revoke(SITE))
        self.assertEqual(self.card(self.wall, OPEN, url=B + "&a=1"), fw.WEB_SITE_CHOICES)
        self.assertEqual(self.card(self.new_task(), OPEN, url=B), fw.WEB_SITE_CHOICES)

    def test_a_full_list_still_lets_this_task_have_the_site(self) -> None:
        for number in range(sites.MAX_SITES):
            self.store.add(f"s{number}.net")
        self.card(self.wall, OPEN, url=A)
        self.answers[0](fw.WEB_ALWAYS_SITE)
        self.assertFalse(self.store.allowed(SITE))
        self.assertIsNone(self.card(self.wall, OPEN, url=B))
        self.assertEqual(self.card(self.new_task(), OPEN, url=B), fw.WEB_SITE_CHOICES)

    def test_a_choice_the_card_did_not_have_keeps_nothing(self) -> None:
        wall = self.new_task(store=None)                    # no remembering: a plain card
        self.assertEqual(self.card(wall, OPEN, url=A), fw.WEB_CHOICES)
        self.answers[-1](fw.WEB_ALWAYS_SITE)                # (it is the call that goes; nothing is kept)
        self.assertEqual(self.store.listed(), [])
        self.assertEqual(self.card(wall, OPEN, url=B), fw.WEB_CHOICES)


class SwitchOffTests(CheckCase):
    def test_off_it_asks_every_time_with_the_plain_card_and_saved_sites_are_ignored(self) -> None:
        self.store.add(SITE)                                 # saved before the switch went off
        wall = self.new_task(store=None)
        for address in (A, B, A):
            self.assertEqual(self.card(wall, OPEN, url=address), fw.WEB_CHOICES)
            self.answers[-1](True)
            self.assertIsNone(self.card(wall, OPEN, url=address))                            # that one call only
        self.assertEqual(len(self.asked), 3)


class WhatGoesOutStillAsksTests(CheckCase):
    """The private-words check: a site that is allowed never lets through what carries the run's private data."""

    def allow_site(self, wall: WebFirewall | None = None) -> WebFirewall:
        wall = wall or self.wall
        self.card(wall, OPEN, url=A)
        self.answers[-1](fw.WEB_ALWAYS_SITE)
        return wall

    def test_a_private_word_in_an_address_asks_with_the_plain_card_even_on_an_allowed_site(self) -> None:
        wall = self.allow_site()
        for address in ("https://www.example.org/who/samantha", "https://docs.example.org/?q=Okonkwo",
                        "https://example.org/?q=%53%61%6d%61%6e%74%68%61", "https://www.example.org/?q=%2553amantha",
                        "https://www.example.org/p?e=samantha.okonkwo@contoso-mail.org"):
            with self.subTest(address=address):
                self.assertEqual(self.card(wall, OPEN, url=address), fw.WEB_CHOICES)
                self.assertEqual(wall.check(OPEN, {"url": address}).code, fw.CARD_BUSY)    # the card is up
                self.answers[-1](False)

    def test_a_private_word_carried_by_a_seen_address_asks_too(self) -> None:
        wall = self.allow_site()
        address = "https://www.example.org/who/halberd"
        wall.book.number(address)
        self.assertEqual(self.card(wall, OPEN, url=address), fw.WEB_CHOICES)

    def test_words_split_across_calls_still_ask(self) -> None:
        wall = self.allow_site()
        self.assertIsNone(self.card(wall, OPEN, url="https://www.example.org/sam"))
        self.assertEqual(self.card(wall, OPEN, url="https://www.example.org/antha"), fw.WEB_CHOICES)

    def test_an_address_that_reads_like_data_asks_with_the_plain_card_and_before_the_site_is_allowed(self) -> None:
        for address in ("https://www.example.org/c/U2FtYW50aGFPa29ua3dvU2FsYXJ5",          # base64
                        "https://www.example.org/?d=4f6b6f6e6b776f2d73616c617279",         # hex
                        "https://www.example.org/" + "a" * 45):                            # one long run
            with self.subTest(address=address):
                self.assertEqual(self.card(self.new_task(), OPEN, url=address), fw.WEB_CHOICES)
        wall = self.allow_site(self.new_task())
        self.assertEqual(self.card(wall, OPEN, url="https://www.example.org/c/U2FtYW50aGFPa29ua3dvU2FsYXJ5"),
                         fw.WEB_CHOICES)

    def test_a_long_slug_of_words_and_a_date_are_no_data(self) -> None:
        address = "https://www.example.org/2026/11/23/the-quiet-laptops-that-cost-less-than-the-loud-ones?page=2"
        self.assertEqual(self.card(self.new_task(), OPEN, url=address), fw.WEB_SITE_CHOICES)

    def test_a_search_never_offers_a_site_and_a_site_never_passes_one(self) -> None:
        wall = self.allow_site()
        for query in ("Samantha Okonkwo salary", "U2FtYW50aGEgT2tvbmt3bw==", "!archive evil.example/c/493021"):
            with self.subTest(query=query):
                self.assertEqual(self.card(wall, SEARCH, query=query), fw.WEB_CHOICES)
                self.answers[-1](False)
        self.assertIsNone(self.card(wall, SEARCH, query="best quiet laptops"))              # as before: no card

    def test_a_fetch_asks_about_its_question_as_a_search_does(self) -> None:
        self.assertEqual(self.card(self.wall, FETCH, url=A, question="what is the price"), fw.WEB_SITE_CHOICES)
        self.answers[-1](fw.WEB_ALLOW_SITE)
        self.assertIsNone(self.card(self.wall, FETCH, url=B, question="what is the price"))
        self.assertEqual(self.card(self.wall, FETCH, url=B, question="Samantha Okonkwo salary"), fw.WEB_CHOICES)
        self.answers[-1](False)
        other = "https://www.example.org/other"
        self.assertEqual(self.card(self.wall, FETCH, url=other, question="U2FtYW50aGEgT2tvbmt3bw=="), fw.WEB_CHOICES)

    def test_a_strict_run_still_judges_what_a_question_says(self) -> None:
        self.wall.go_strict()
        self.assertEqual(self.card(self.wall, FETCH, url=A, question="what is the price"), fw.WEB_SITE_CHOICES)
        self.answers[-1](fw.WEB_ALLOW_SITE)
        self.assertIsNone(self.card(self.wall, FETCH, url=B, question="what is the price"))
        self.assertEqual(self.card(self.wall, FETCH, url="https://www.example.org/q", question="zxqvt plorbnik wumpf"),
                         fw.WEB_CHOICES)

    def test_a_number_of_the_owner_s_own_in_an_address_is_a_plain_card_in_a_clean_run(self) -> None:
        wall = self.new_task(private=False)
        wall.owner_said("my locker code is 48213")
        self.assertEqual(self.card(wall, OPEN, url="https://www.example.org/?c=48213"), fw.WEB_CHOICES)

    def test_a_clean_run_needs_no_card_for_an_address_as_before(self) -> None:
        self.assertIsNone(self.card(self.new_task(private=False), OPEN, url=A))

    def test_a_pc_control_card_is_never_a_site_card(self) -> None:
        held = self.wall.ask_once("pc_control", "('volume', 'set')", "Jarvis wants to turn the volume to 30")
        self.assertEqual(held.code, fw.WAITING)
        self.assertEqual(self.asked[-1][1], fw.WEB_CHOICES)

    def test_logs_hold_a_hash_never_the_site_or_address(self) -> None:
        with self.assertLogs(fw.logger, level="INFO") as logs:
            self.allow_site()
            self.assertIsNone(self.card(self.wall, OPEN, url=B))
        text = "\n".join(logs.output)
        self.assertNotIn("example", text)
        self.assertIn(sites.site_hash(SITE), text)


class RunCase(test_agent_firewall.FirewallRunCase):
    """A whole run on the real endpoint: the firewall with a store."""

    PAGES = {A: FakePage(title="One", text="Page one."), B: FakePage(title="Two", text="Page two."),
             C: FakePage(title="Three", text="Page three.")}

    def setUp(self) -> None:
        super().setUp()
        self.store = SiteAllowances(self.root / "data")
        self.firewall = WebFirewall(self.session.book, sites=self.store)


class RunTests(RunCase):
    def test_a_click_on_allow_this_site_and_the_second_page_of_the_site_has_no_card(self) -> None:
        said: dict[str, Any] = {}

        def script(engine: FakeEngine) -> None:
            engine.wait_message()
            said["first"] = engine.call("open_page", url=A)
            engine.end_turn("Waiting.")
            said["told"] = from_jarvis(engine)
            said["again"] = engine.call("open_page", url=A)
            said["same_site"] = engine.call("open_page", url=B)
            engine.call("finish", summary="Read two pages.", outcome="done")
            engine.end_turn("Done.")

        self.on_question = lambda question: self.run_.answer(question.id, fw.WEB_ALLOW_SITE)
        engine = self.go(script)
        self.assertEqual(self.done(engine).code, ar.C_FINISHED)
        self.assertEqual(self.text(said["first"]), tools.WAIT_TEXT)
        self.assertEqual(said["told"], ar.WEB_SITE_ALLOWED_TEXT)
        self.assertIn("Page one.", self.text(said["again"]))
        self.assertIn("Page two.", self.text(said["same_site"]))
        self.assertEqual(len(self.questions), 1)
        self.assertEqual(self.questions[0].choices, fw.WEB_SITE_CHOICES)
        self.assertEqual(self.browser.loads, [A, B])
        self.assertEqual(self.store.listed(), [])

    def test_always_allow_this_site_is_kept(self) -> None:
        said: dict[str, Any] = {}

        def script(engine: FakeEngine) -> None:
            engine.wait_message()
            engine.call("open_page", url=A)
            engine.end_turn("Waiting.")
            said["told"] = from_jarvis(engine)
            engine.call("open_page", url=A)
            engine.call("finish", summary="Read one page.", outcome="done")
            engine.end_turn("Done.")

        self.on_question = lambda question: self.run_.answer(question.id, fw.WEB_ALWAYS_SITE)
        engine = self.go(script)
        self.assertEqual(self.done(engine).code, ar.C_FINISHED)
        self.assertEqual(said["told"], ar.WEB_SITE_ALLOWED_TEXT)
        self.assertEqual(SiteAllowances(self.root / "data").listed(), [SITE])
        self.assertIn(ar.HOW_ALLOWED, [event.text for event in self.events if event.kind == ar.E_QUESTION_GONE])

    def test_typed_words_never_allow_a_site(self) -> None:
        said: dict[str, Any] = {}
        waiting = threading.Event()

        def script(engine: FakeEngine) -> None:
            engine.wait_message()
            engine.call("open_page", url=A)
            engine.end_turn("Waiting.")
            waiting.set()
            said["typed"] = engine.wait_message()
            said["again"] = engine.call("open_page", url=B)
            engine.end_turn("Waiting still.")
            said["click"] = engine.wait_message()
            engine.call("finish", summary="He said no.", outcome="partial")
            engine.end_turn("Done.")

        engine = self.go(script)
        self.assertTrue(waiting.wait(10))
        self.assertTrue(wait_until(lambda: bool(self.questions)))
        question = self.questions[0]
        self.assertEqual(self.run_.owner_says("Always allow this site"), "sent")      # his words go in as his words
        self.assertIsNotNone(self.run_.waiting)                       # the card still waits for a click
        self.assertTrue(wait_until(lambda: "again" in said))
        self.assertEqual(self.browser.loads, [])
        self.assertEqual(self.store.listed(), [])
        self.assertTrue(self.run_.answer(question.id, "Don't"))
        self.assertEqual(self.done(engine).outcome, "partial")
        self.assertEqual(said["click"], ar.WEB_DECLINED_TEXT)

    def test_a_site_word_answers_only_a_card_that_has_it(self) -> None:
        plain = ar.OwnerQuestion("q", ar.Q_WEB, "t", fw.WEB_CHOICES)
        site = ar.OwnerQuestion("q", ar.Q_WEB, "t", fw.WEB_SITE_CHOICES)
        for word in (ar.WEB_ALLOW_WORD, *ar.WEB_SITE_WORDS):
            self.assertEqual(ar._web_allows(plain, word), word == ar.WEB_ALLOW_WORD, word)     # noqa: SLF001
        self.assertTrue(ar._web_allows(site, fw.WEB_ALLOW_SITE))                                  # noqa: SLF001
        self.assertTrue(ar._web_allows(site, fw.WEB_ALWAYS_SITE))                                 # noqa: SLF001
        self.assertFalse(ar._web_allows(site, fw.WEB_DONT))                                       # noqa: SLF001
        self.assertEqual(ar.WEB_SITE_WORDS, (fw.WEB_ALLOW_SITE, fw.WEB_ALWAYS_SITE))
        self.assertEqual(ar.WEB_ALLOW_WORD, fw.WEB_ALLOW)


class SiteCardAppTests(test_agent_feed.FeedApp):
    """The app: the card's three buttons, the click, the Approvals line with Stop, the next task, the switch."""

    def pages(self) -> dict[str, FakePage]:
        return {A: FakePage(title="One", text="Page one."), B: FakePage(title="Two", text="Page two."),
                C: FakePage(title="Three", text="Page three.")}

    def tasks(self, scripts: list[Callable[[FakeEngine], None]], agent: str = "") -> None:
        browser = FakeBrowser(self.pages())
        self.make_agent(*[FakeEngine(script) for script in scripts], browser=browser, timing=WEB_TIMING, agent=agent)

    def begin(self, held: threading.Event) -> None:
        """A task starts (its words are the owner's own) and its run holds something private before it calls."""
        self.assertTrue(self.c.agent.start("look at the laptops"))
        self.started_task()
        self.c.agent.firewall.note_private()
        held.set()

    def stop_and_end(self) -> None:
        self.c.agent.stop("test")
        self.assertTrue(wait_for(lambda: self.c.agent.last_end is not None, timeout=15))
        settle()

    def test_allow_this_site_for_the_task_and_the_next_site_asks(self) -> None:
        held, said = threading.Event(), {}

        def script(engine: FakeEngine) -> None:
            engine.wait_message()
            held.wait(10)
            engine.call("open_page", url=A)
            engine.end_turn("Waiting.")
            said["told"] = from_jarvis(engine)
            engine.call("open_page", url=A)
            said["same"] = engine.call("open_page", url=B)
            engine.call("open_page", url=C)
            engine.end_turn("Waiting again.")
            said["told2"] = from_jarvis(engine)
            engine.end_turn("Idle.")
            threading.Event().wait(20)

        self.tasks([script])
        self.begin(held)
        card = self.asked_card()
        self.assertEqual([button.text for button in card.task().buttons],
                         ["Don't", "Always allow this site", "Allow this site"])
        self.assertEqual(card.task().body, f"Jarvis wants to open {A}")
        for typed in ("yes", "Allow this site", "always allow this site"):    # words, and nothing more
            self.type_it(typed)
            self.assertEqual(self.desktop.waiting_count(), 1, typed)
        self.press("choice:0")
        self.assertTrue(wait_for(lambda: "same" in said, timeout=10))
        self.assertIn("Page two.", FakeEngine.text_of(said["same"]))      # the same site passed with no card
        self.assertEqual(said["told"], ar.WEB_SITE_ALLOWED_TEXT)
        card = self.asked_card()                                          # the other site asks
        self.assertEqual(card.task().body, f"Jarvis wants to open {C}")
        self.press("choice:1")                                            # Don't
        self.assertTrue(wait_for(lambda: "told2" in said, timeout=10))
        self.assertEqual(said["told2"], ar.WEB_DECLINED_TEXT)
        self.assertEqual(self.fake_browser.loads, [A, B])
        self.assertEqual(self.c.agent.sites.listed(), [])
        self.stop_and_end()

    def test_always_is_listed_in_approvals_with_stop_and_the_next_task_passes_it(self) -> None:
        held, said = threading.Event(), {}

        def first(engine: FakeEngine) -> None:
            engine.wait_message()
            held.wait(10)
            engine.call("open_page", url=A)
            engine.end_turn("Waiting.")
            said["told"] = from_jarvis(engine)
            engine.call("open_page", url=A)
            engine.call("finish", summary=SUMMARY, outcome="done")
            engine.end_turn("Done.")

        held2, again = threading.Event(), threading.Event()

        def second(engine: FakeEngine) -> None:
            engine.wait_message()
            held2.wait(10)
            said["next"] = engine.call("open_page", url=B)
            engine.call("finish", summary=SUMMARY, outcome="done")
            engine.end_turn("Done.")
            again.set()

        self.tasks([first, second])
        self.begin(held)
        self.asked_card()
        self.press("choice:2")                                            # Always allow this site
        self.assertTrue(wait_for(lambda: self.c.agent.last_end is not None, timeout=15))
        settle()
        self.assertEqual(self.c.agent.sites.listed(), [SITE])
        raw = (Path(self.c.config.data_dir) / sites.FILE).read_bytes()
        raw.decode("ascii")
        self.assertIn(SITE, json.loads(raw)["sites"])
        # Approvals > What I do on my own: a plain line with Stop (the existing row and button).
        rules = self.c._own_items()[1]                                    # noqa: SLF001
        line = [item for item in rules if item.key == approvals_view.SITE_KEY + SITE]
        self.assertEqual([item.text for item in line], [f"Open {SITE} during tasks"])
        self.assertEqual([(b.what, b.text, b.name) for b in line[0].buttons],
                         [(approvals_view.OWN_STOP, "Stop", f"Stop opening {SITE} during tasks")])
        self.c._sync_own()                                                # noqa: SLF001
        rows = self.reading.approvals_stage.queue.own_rows("rules")
        row = next(row for row in rows if row.item.key == approvals_view.SITE_KEY + SITE)
        self.assertEqual([button.accessibleName() for button in row.buttons], [f"Stop opening {SITE} during tasks"])
        # The next task passes the site with no card.
        self.c.agent.last_end = None
        self.assertTrue(self.c.agent.start("look at the other page"))
        self.c.agent.firewall.note_private()
        held2.set()
        self.assertTrue(again.wait(15))
        self.assertTrue(wait_for(lambda: self.c.agent.last_end is not None, timeout=15))
        self.assertIn("Page two.", FakeEngine.text_of(said["next"]))
        self.assertEqual(self.feed.waits(), 0)
        self.assertEqual(self.fake_browser.loads, [A, B])
        # Stop: the line goes, the file too, and the site asks again.
        self.c.on_own_requested(approvals_view.OWN_STOP, approvals_view.SITE_KEY + SITE)
        self.assertEqual(self.c.agent.sites.listed(), [])
        self.assertNotIn(approvals_view.SITE_KEY + SITE, [item.key for item in self.c._own_items()[1]])   # noqa: SLF001
        self.assertEqual(sites.SiteAllowances(self.c.config.data_dir).listed(), [])

    def test_the_switch_off_asks_every_time_and_lists_nothing(self) -> None:
        held, said = threading.Event(), {}

        def script(engine: FakeEngine) -> None:
            engine.wait_message()
            held.wait(10)
            engine.call("open_page", url=A)
            engine.end_turn("Waiting.")
            said["told"] = from_jarvis(engine)
            engine.call("open_page", url=A)
            engine.call("open_page", url=B)
            engine.end_turn("Waiting again.")
            said["told2"] = from_jarvis(engine)
            engine.end_turn("Idle.")
            threading.Event().wait(20)

        self.tasks([script], agent="\n[autonomy]\nweb_sites = false\n")
        self.assertIsNone(self.c.agent.sites)
        self.begin(held)
        card = self.asked_card()
        self.assertEqual([button.text for button in card.task().buttons], ["Don't", "Allow"])
        self.press("choice:0")
        self.assertTrue(wait_for(lambda: said.get("told") == ar.WEB_ALLOWED_TEXT, timeout=10))
        card = self.asked_card()                                          # the second page of the same site asks
        self.assertEqual(card.task().body, f"Jarvis wants to open {B}")
        self.assertEqual([button.text for button in card.task().buttons], ["Don't", "Allow"])
        self.assertFalse([item for item in self.c._own_items()[1] if item.key.startswith(approvals_view.SITE_KEY)])  # noqa: SLF001
        self.stop_and_end()


class FeedChoiceTests(unittest.TestCase):
    def test_a_card_with_other_choices_is_the_plain_two(self) -> None:
        from briefing_reader.agent_feed import TaskFeed
        for choices in ((), ("Allow",), ("a", "b", "c"), ("Allow", "Don't", "x")):
            question = ar.OwnerQuestion("q", ar.Q_WEB, "t", choices)
            self.assertEqual(TaskFeed._web_choices(question), fw.WEB_CHOICES)                  # noqa: SLF001
        self.assertEqual(TaskFeed._web_choices(ar.OwnerQuestion("q", ar.Q_WEB, "t", fw.WEB_SITE_CHOICES)),   # noqa: SLF001
                         fw.WEB_SITE_CHOICES)


class HygieneTests(unittest.TestCase):
    def test_the_new_files_are_lf_and_ascii(self) -> None:
        root = Path(__file__).resolve().parent.parent
        for path in (root / "briefing_reader" / "agent" / "sites.py", Path(__file__)):
            raw = path.read_bytes()
            raw.decode("ascii")
            self.assertNotIn(b"\r", raw)
            self.assertNotIn(b"\x08", raw)
            self.assertNotIn(b"\x0c", raw)


if __name__ == "__main__":
    logging.disable(logging.NOTSET)
    unittest.main()
