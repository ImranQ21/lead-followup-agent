"""The sheet can stop follow-ups and add display details, and nothing else."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from outreach import sheet
from outreach.gmail import SCOPES, covers, scopes_for
from outreach.store import Contact, Store

HEAD = ["email", "name", "company_or_domain", "replied_or_bounced", "notes_for_claude"]
HEAD += ["next_action"]
FOLLOW = "Follow-up tool only, after 7 days, Zaid approval"


def person(email: str, company: str = "", result: str = "no reply recorded", step: str = FOLLOW):
    return [email, "", company, result, "", step]


class SheetTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)

    def test_only_real_reasons_stop_follow_ups(self) -> None:
        rows = [
            person("Wait@x.com"),
            person("replied@x.com", result="replied"),
            person("bounced@x.com", result="bounced"),
            person("no@x.com", step="Do not contact this address again"),
            person("done@x.com", step="Do not contact this address again"),
        ]
        store = Store(self.home / "state.json")
        for row in rows:
            store.add(Contact(email=row[0], track="t", status="sent"))
        store.contacts["done@x.com"].status = "opted_out"
        stopped = sheet.stop_contacts(store, sheet.parse([HEAD, *rows]))
        self.assertEqual(stopped, ["replied@x.com", "bounced@x.com", "no@x.com"])
        saved = {e: c.status for e, c in Store(self.home / "state.json").contacts.items()}
        self.assertEqual(saved["wait@x.com"], "sent")
        self.assertEqual(saved["no@x.com"], "closed")
        self.assertEqual(saved["done@x.com"], "opted_out")

    def test_stop_on_either_of_two_rows_counts(self) -> None:
        people = sheet.parse([HEAD, person("a@x.com", result="bounced"), person("a@x.com")])
        self.assertEqual(people["a@x.com"]["stop"], "bounced")

    def test_company_ignores_domains_and_leftover_text(self) -> None:
        cells = ["acme.com", "Your Work on Early Career", "Bain & Company"]
        people = sheet.parse([HEAD] + [person(f"{n}@x.com", c) for n, c in enumerate(cells)])
        self.assertEqual([p["company"] for p in people.values()], ["", "", "Bain & Company"])

    def test_short_and_blank_rows_are_fine(self) -> None:
        self.assertEqual(list(sheet.parse([HEAD, [], ["a@x.com"], ["not an email"]])), ["a@x.com"])

    def test_renamed_column_is_reported(self) -> None:
        with self.assertRaisesRegex(ValueError, "next_action"):
            sheet.parse([HEAD[:-1], ["a@x.com"]])

    def test_sheet_permission_is_asked_for_only_when_set_up(self) -> None:
        token = self.home / "token.json"
        self.assertFalse(covers(token, SCOPES))
        token.write_text(json.dumps({"scopes": SCOPES}), encoding="utf-8")
        self.assertTrue(covers(token, scopes_for(self.home)))
        (self.home / "sheet.json").write_text("{}", encoding="utf-8")
        self.assertFalse(covers(token, scopes_for(self.home)))


if __name__ == "__main__":
    unittest.main()
