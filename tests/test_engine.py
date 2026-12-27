"""Safety rules, checked against a fake Gmail."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from outreach.engine import Engine
from outreach.store import Store

NOW = datetime(2027, 1, 4, 9, 0)
TODAY = NOW.date()
TRACKS = {
    "t": {
        "subject": "Question For {company}",
        "body": "Hello, {company}",
        "followup": "Following up.",
        "label": "Outreach",
        "followup_days": 7,
    }
}


class FakeGmail:
    address = "me@example.com"

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.threads: dict[str, list[dict]] = {}
        self.bounced: set[str] = set()

    def send(self, to: str, subject: str, body: str, **extra: str) -> tuple[str, str, str]:
        self.sent.append({"to": to, "subject": subject, "body": body, **extra})
        thread = extra.get("thread_id") or f"th-{to}"
        self.threads.setdefault(thread, []).append({"from": self.address, "to": to})
        return f"m{len(self.sent)}", thread, f"<{len(self.sent)}@x>"

    def thread(self, thread_id: str) -> list[dict]:
        return self.threads.get(thread_id, [])

    def bounces_for(self, email: str, since="") -> bool:
        return email in self.bounced

    def add_label(self, message_id: str, name: str) -> None:
        pass


class EngineTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "state.json"
        self.engine = Engine(Store(self.path), TRACKS, delay=0)
        self.gmail = FakeGmail()
        for n in range(3):
            self.engine.add_contact(email=f"p{n}@x.com", track="t", company=f"C{n}")

    def send_batch(self, **kwargs: object) -> dict:
        batch = self.engine.preview("t", now=NOW, **kwargs)
        self.engine.approve(batch["batch_id"])
        return self.engine.send(batch["batch_id"], self.gmail, TODAY)

    def test_unapproved_batch_sends_nothing(self) -> None:
        batch = self.engine.preview("t", now=NOW)
        with self.assertRaises(PermissionError):
            self.engine.send(batch["batch_id"], self.gmail, TODAY)
        self.assertEqual(self.gmail.sent, [])

    def test_there_is_no_daily_limit(self) -> None:
        for n in range(3, 40):
            self.engine.add_contact(email=f"p{n}@x.com", track="t", company=f"C{n}")
        self.assertEqual(len(self.send_batch()["sent"]), 40)

    def test_same_batch_never_double_sends(self) -> None:
        batch = self.engine.preview("t", now=NOW)
        self.engine.approve(batch["batch_id"])
        self.engine.send(batch["batch_id"], self.gmail, TODAY)
        self.engine.send(batch["batch_id"], self.gmail, TODAY + timedelta(days=1))
        self.assertEqual(len(self.gmail.sent), 3)

    def test_two_follow_up_batches_send_once(self) -> None:
        self.send_batch()
        later = NOW + timedelta(days=8)
        batches = [self.engine.preview("t", follow_up=True, now=later) for _ in range(2)]
        for n, batch in enumerate(batches):
            self.engine.approve(batch["batch_id"])
            self.engine.send(batch["batch_id"], self.gmail, later.date() + timedelta(days=n))
        self.assertEqual(len(self.gmail.sent), 6)

    def test_import_marks_people_already_emailed(self) -> None:
        self.gmail.threads_with_label = lambda name: ["old"]
        self.gmail.threads["old"] = [
            {"from": "me@example.com", "to": "a@x.com", "date": "Mon, 14 Dec 2026 10:00:00 -0600"}
        ]
        self.assertEqual(self.engine.import_label(self.gmail, "t", "Outreach"), 1)
        self.assertFalse(self.engine.add_contact(email="a@x.com", track="t"))
        self.assertEqual(self.engine.store.contacts["a@x.com"].follow_up_on, "2026-12-21")

    def test_duplicate_address_is_rejected(self) -> None:
        self.assertFalse(self.engine.add_contact(email="P0@x.com", track="t"))

    def test_reply_and_bounce_stop_follow_ups(self) -> None:
        self.send_batch()
        self.gmail.threads["th-p0@x.com"].append({"from": "p0@x.com"})
        self.gmail.bounced.add("p1@x.com")
        later = TODAY + timedelta(days=8)
        self.engine.sync(self.gmail, later)
        due = [c.email for c in self.engine.due("t", follow_up=True, today=later)]
        self.assertEqual(due, ["p2@x.com"])

    def test_unanswered_reply_is_flagged_until_you_answer(self) -> None:
        self.send_batch()
        thread = self.gmail.threads["th-p0@x.com"]
        thread.append({"from": "p0@x.com", "date": "Tue, 5 Jan 2027 10:00:00 -0600"})
        self.engine.sync(self.gmail)
        contact = self.engine.store.contacts["p0@x.com"]
        self.assertEqual(contact.answer_since, "2027-01-05")
        thread.append({"from": "me@example.com"})
        self.engine.sync(self.gmail)
        self.assertEqual(contact.answer_since, "")

    def test_auto_reply_does_not_stop_follow_up(self) -> None:
        self.send_batch()
        self.gmail.threads["th-p0@x.com"].append(
            {"from": "p0@x.com", "auto-submitted": "auto-replied"}
        )
        self.engine.sync(self.gmail)
        self.assertEqual(self.engine.store.contacts["p0@x.com"].status, "sent")

    def test_one_follow_up_in_the_same_thread(self) -> None:
        self.send_batch()
        later = NOW + timedelta(days=8)
        batch = self.engine.preview("t", follow_up=True, now=later)
        self.engine.approve(batch["batch_id"])
        self.engine.send(batch["batch_id"], self.gmail, later.date())
        self.assertEqual(self.gmail.sent[-1]["thread_id"][:3], "th-")
        self.assertTrue(self.gmail.sent[-1]["subject"].startswith("Re: "))
        self.assertEqual(
            self.engine.due("t", follow_up=True, today=date(2027, 3, 1)),
            [],
        )

    def test_missing_field_is_reported_not_sent(self) -> None:
        self.engine.add_contact(email="blank@x.com", track="t")
        result = self.engine.preview("t", now=NOW)
        self.assertEqual(len(result["drafts"]), 3)
        self.assertIn("blank@x.com", result["problems"][0])


class StartDateTest(unittest.TestCase):
    def test_start_date_holds_follow_ups(self):
        with tempfile.TemporaryDirectory() as folder:
            track = {"followup": "x", "start_date": "2027-01-05"}
            engine = Engine(Store(Path(folder) / "s.json"), {"t": track})
            engine.add_contact(
                email="a@example.com",
                track="t",
                status="sent",
                thread_id="1",
                follow_up_on="2026-12-01",
            )
            self.assertEqual(engine.due("t", follow_up=True, today=date(2027, 1, 4)), [])
            self.assertEqual(len(engine.due("t", follow_up=True, today=date(2027, 1, 5))), 1)


if __name__ == "__main__":
    unittest.main()


class FastSyncTest(unittest.TestCase):
    def test_only_suspect_threads_are_opened(self):
        opened = []

        class Quick:
            address = "me@example.com"

            def incoming_threads(self, since):
                return {"2"}

            def bounce_mentions(self, groups, since):
                return [False] * len(groups)

            def bounces_for(self, email, since=""):
                raise AssertionError("no bounce was mentioned")

            def thread(self, thread_id):
                opened.append(thread_id)
                return [{"from": "them@example.com"}]

        with tempfile.TemporaryDirectory() as folder:
            engine = Engine(Store(Path(folder) / "s.json"), {"t": {"followup": "x"}})
            for n in "12":
                engine.add_contact(
                    email=f"p{n}@example.com",
                    track="t",
                    status="sent",
                    thread_id=n,
                    follow_up_on="2026-12-20",
                )
            changed = engine.sync(Quick())
        self.assertEqual(opened, ["2"])
        self.assertEqual(changed["replied"], ["p2@example.com"])
