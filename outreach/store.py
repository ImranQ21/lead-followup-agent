"""Contacts, batches and the send log, kept in one local JSON file."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any

STATUSES = ("new", "sent", "replied", "bounced", "opted_out", "closed")
# A contact in one of these states is never emailed again.
STOPPED = frozenset({"replied", "bounced", "opted_out", "closed"})


@dataclass
class Contact:
    """One person or inbox you are writing to."""

    email: str
    track: str
    name: str = ""
    company: str = ""
    segment: str = ""
    notes: str = ""
    status: str = "new"
    follow_up_on: str = ""
    followups_sent: int = 0
    thread_id: str = ""
    message_id: str = ""
    subject: str = ""
    last_sent: str = ""
    answer_since: str = ""  # date of their message you have not answered yet

    def __post_init__(self) -> None:
        self.email = self.email.strip().lower()
        if self.email.count("@") != 1 or any(c in self.email for c in " ,;<>"):
            raise ValueError(f"Not a single email address: {self.email!r}")
        if self.status not in STATUSES:
            raise ValueError(f"Invalid status {self.status!r}; use one of {', '.join(STATUSES)}")


class Store:
    """JSON-backed state. Email address is the unique key across every track."""

    def __init__(self, path: Path) -> None:
        self.path = path
        data: dict[str, Any] = {}
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
        self.contacts = {c["email"]: Contact(**c) for c in data.get("contacts", [])}
        self.batches: dict[str, dict[str, Any]] = data.get("batches", {})
        self.log: list[dict[str, str]] = data.get("log", [])

    def save(self) -> None:
        """Write atomically so an interrupted run cannot corrupt the history."""
        data = {
            "contacts": [asdict(c) for c in self.contacts.values()],
            "batches": self.batches,
            "log": self.log,
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def add(self, contact: Contact) -> bool:
        """Add a contact. Returns False if that address is already tracked."""
        if contact.email in self.contacts:
            return False
        self.contacts[contact.email] = contact
        return True

    def sent_on(self, day: date) -> int:
        """Number of emails sent on a given day, across all tracks."""
        return sum(1 for entry in self.log if entry["date"] == day.isoformat())
