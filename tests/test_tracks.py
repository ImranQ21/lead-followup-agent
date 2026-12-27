"""The shipped example tracks must render completely."""

from __future__ import annotations

import unittest
from datetime import datetime
from pathlib import Path

from outreach.compose import compose, load_tracks
from outreach.store import Contact

TRACKS = load_tracks(Path("examples/tracks.json"))
NOW = datetime(2027, 1, 4, 14, 0)


class TrackTests(unittest.TestCase):
    def test_internship_uses_the_written_line(self) -> None:
        contact = Contact(
            email="a@x.com", track="internship", name="Ms. Lee", company="Acme", notes="IE alum"
        )
        draft = compose(
            contact,
            TRACKS["internship"],
            follow_up=False,
            now=NOW,
            writer=lambda *_: "I came across your work.",
        )
        self.assertIn("Good afternoon Ms. Lee,", draft["body"])
        self.assertIn("I came across your work.", draft["body"])
        self.assertIn("Acme", draft["subject"])

    def test_internship_needs_a_fact(self) -> None:
        contact = Contact(email="a@x.com", track="internship", name="Ms. Lee", company="Acme")
        with self.assertRaises(ValueError):
            compose(contact, TRACKS["internship"], follow_up=False, now=NOW)

    def test_startup_works_without_a_name_or_ai(self) -> None:
        contact = Contact(email="info@x.com", track="startup", segment="example")
        draft = compose(contact, TRACKS["startup"], follow_up=False, now=NOW)
        self.assertTrue(draft["body"].startswith("Hello,"))
        self.assertIn("1. Who handles this today?", draft["body"])

    def test_follow_up_has_no_greeting_and_keeps_the_subject(self) -> None:
        contact = Contact(email="a@x.com", track="internship", subject="Summer 2027 | Me")
        draft = compose(contact, TRACKS["internship"], follow_up=True, now=NOW)
        self.assertEqual(draft["subject"], "Re: Summer 2027 | Me")
        self.assertTrue(draft["body"].startswith("I wanted to follow up"))


if __name__ == "__main__":
    unittest.main()
