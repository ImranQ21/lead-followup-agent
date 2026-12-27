"""Turn a track's templates, plus an optional AI-written line, into a draft."""

from __future__ import annotations

import json
import string
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from outreach.store import Contact

Writer = Callable[[str, str], str]  # (instructions, facts) -> one short paragraph


def load_tracks(path: Path) -> dict[str, dict[str, Any]]:
    """Load track definitions (templates and rules)."""
    if not path.exists():
        raise FileNotFoundError(f"{path} not found. Copy examples/tracks.json to {path}.")
    return json.loads(path.read_text(encoding="utf-8"))


def greeting_word(now: datetime) -> str:
    """'morning', 'afternoon' or 'evening' for the current local time."""
    if now.hour < 12:
        return "morning"
    return "afternoon" if now.hour < 17 else "evening"


def _fill(template: str, values: dict[str, str]) -> str:
    """Fill {placeholders}, refusing to produce an email with a blank in it."""
    for _, field, _, _ in string.Formatter().parse(template):
        if field and not values.get(field):
            raise ValueError(f"Missing value for {{{field}}}")
    return template.format_map(values)


def compose(
    contact: Contact,
    track: dict[str, Any],
    *,
    follow_up: bool,
    now: datetime,
    writer: Writer | None = None,
) -> dict[str, str]:
    """Return {'subject', 'body'} for one contact."""
    values = {
        "name": contact.name,
        "company": contact.company,
        "notes": contact.notes,
        "time_of_day": greeting_word(now),
        "hello": f"Hello {contact.name}," if contact.name else "Hello,",
        **track.get("values", {}),
        **track.get("segments", {}).get(contact.segment, {}),
    }
    if follow_up:
        # Replies in an existing thread keep its subject.
        subject = contact.subject
        if not subject.lower().startswith("re:"):
            subject = f"Re: {subject}"
        return {"subject": subject, "body": _fill(track["followup"], values)}

    if "{personal_line}" in track["body"]:
        if not contact.notes:
            raise ValueError("This track needs notes: one true fact about the person")
        if writer is None:
            raise ValueError("This track needs ANTHROPIC_API_KEY for the personal line")
        facts = f"Name: {contact.name}\nCompany: {contact.company}\nFacts: {contact.notes}"
        values["personal_line"] = writer(track["ai_instructions"], facts).strip()

    body = _fill(track["body"], values)
    if "\u2014" in body:
        body = body.replace("\u2014", ",")
    return {"subject": _fill(track["subject"], values), "body": body}


def claude_writer(model: str) -> Writer:
    """Writer backed by the Claude API."""
    import anthropic

    client = anthropic.Anthropic()

    def write(instructions: str, facts: str) -> str:
        reply = client.messages.create(
            model=model,
            max_tokens=200,
            system=instructions + " Use only the facts given. Never invent anything. No em dashes.",
            messages=[{"role": "user", "content": facts}],
        )
        return reply.content[0].text

    return write
