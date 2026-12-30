"""The retired "Open" cards' log line is said once per change, not at every 5-minute refresh (bug hunt E-B5)."""

from __future__ import annotations

import logging
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from briefing_reader import ui
from briefing_reader.actions import OPEN

NOW = datetime(2026, 10, 5, 9, 0, tzinfo=timezone.utc)


def fake(retired_ids: set[str]) -> SimpleNamespace:
    return SimpleNamespace(_now=lambda: NOW, _store=SimpleNamespace(is_decided=lambda card_id: False),
                           _al=SimpleNamespace(retired=lambda card_id, now: card_id in retired_ids))


def cards(*ids: str) -> list[SimpleNamespace]:
    return [SimpleNamespace(kind=OPEN, id=card_id) for card_id in ids]


class RetiredOpenLogTests(unittest.TestCase):
    def lines(self, controller: SimpleNamespace, shown: list[SimpleNamespace]) -> list[str]:
        logger = logging.getLogger("briefing_reader.ui")
        with self.assertLogs(logger, logging.DEBUG) as logs:
            logger.debug("marker")
            kept = ui.AppController._open_current(controller, shown)
        self.assertEqual([card.id for card in kept], [card.id for card in shown if card.id not in {"a", "b", "c"}
                                                      or card.id not in controller.retired_now])
        return [line for line in logs.output if "no longer shown" in line]

    def test_the_same_retired_cards_are_logged_once(self) -> None:
        controller = fake({"a", "b"})
        controller.retired_now = {"a", "b"}
        self.assertEqual(len(self.lines(controller, cards("a", "b", "x"))), 1)
        for _ in range(5):                                             # five refreshes, nothing new
            self.assertEqual(self.lines(controller, cards("a", "b", "x")), [])
        controller._al = fake({"a", "b", "c"})._al                    # one more retires: said again
        controller.retired_now = {"a", "b", "c"}
        said = self.lines(controller, cards("a", "b", "c", "x"))
        self.assertEqual(len(said), 1)
        self.assertIn("3 \"Open\" card(s)", said[0])


if __name__ == "__main__":
    unittest.main()
