"""The rules: who is due, what gets approved, what may be sent."""

from __future__ import annotations

import secrets
import time
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

from outreach.compose import Writer, compose
from outreach.gmail import address_of, recipients_of
from outreach.store import STOPPED, Contact, Store


class Engine:
    """Outreach operations shared by the CLI and the MCP server."""

    def __init__(
        self,
        store: Store,
        tracks: dict[str, dict[str, Any]],
        *,
        delay: float = 20.0,
    ) -> None:
        self.store = store
        self.tracks = tracks
        self.delay = delay

    def track(self, name: str) -> dict[str, Any]:
        """Look up a track definition."""
        if name not in self.tracks:
            raise ValueError(f"Unknown track {name!r}. Tracks: {', '.join(self.tracks)}")
        return self.tracks[name]

    def add_contact(self, **fields: str) -> bool:
        """Track a new contact. False if the address is already known."""
        self.track(fields["track"])
        added = self.store.add(Contact(**fields))
        if added:
            self.store.save()
        return added

    def set_status(self, email: str, status: str) -> None:
        """Manually mark a contact, for example opted_out or closed."""
        contact = self.store.contacts[email.lower()]
        self.store.contacts[contact.email] = Contact(**{**vars(contact), "status": status})
        self.store.save()

    def due(self, track: str, *, follow_up: bool, today: date) -> list[Contact]:
        """Contacts eligible for a first email or a follow-up."""
        limit = self.track(track).get("max_followups", 1)
        # Optional "start_date" in a track holds its follow-ups until that day.
        if follow_up and today.isoformat() < self.track(track).get("start_date", ""):
            return []
        out = []
        for c in self.store.contacts.values():
            if c.track != track or c.status in STOPPED:
                continue
            if not follow_up and c.status == "new":
                out.append(c)
            elif (
                follow_up
                and c.status == "sent"
                and c.thread_id
                and c.followups_sent < limit
                and c.follow_up_on
                and c.follow_up_on <= today.isoformat()
            ):
                out.append(c)
        return out

    def preview(
        self,
        track: str,
        *,
        follow_up: bool = False,
        limit: int | None = None,
        now: datetime | None = None,
        writer: Writer | None = None,
    ) -> dict[str, Any]:
        """Draft a batch and store it unapproved. Nothing is sent."""
        now = now or datetime.now()
        config = self.track(track)
        drafts, problems = [], []
        for c in self.due(track, follow_up=follow_up, today=now.date()):
            if limit and len(drafts) >= limit:
                break
            try:
                draft = compose(c, config, follow_up=follow_up, now=now, writer=writer)
            except ValueError as exc:
                problems.append(f"{c.email}: {exc}")
                continue
            drafts.append({"email": c.email, **draft})
        batch_id = secrets.token_hex(3)
        self.store.batches[batch_id] = {
            "track": track,
            "follow_up": follow_up,
            "created": now.isoformat(timespec="seconds"),
            "approved": False,
            "drafts": drafts,
        }
        self.store.save()
        return {"batch_id": batch_id, "drafts": drafts, "problems": problems}

    def batch(self, batch_id: str) -> dict[str, Any]:
        """A stored batch."""
        if batch_id not in self.store.batches:
            raise ValueError(f"No batch {batch_id!r}")
        return self.store.batches[batch_id]

    def approve(self, batch_id: str) -> None:
        """Mark a batch as read and approved. Only the CLI calls this."""
        self.batch(batch_id)["approved"] = True
        self.store.save()

    def sync(self, gmail: Any, today: date | None = None) -> dict[str, list[str]]:
        """Stop contacting anyone who replied or whose email bounced."""
        changed: dict[str, list[str]] = {"replied": [], "bounced": []}
        waiting = [c for c in self.store.contacts.values() if c.status == "sent" and c.thread_id]
        # One search for all incoming mail and a few grouped bounce searches, so only
        # the threads and addresses that could have changed are looked at one by one.
        since = min((self._emailed_since(c) for c in waiting), default="")
        incoming = gmail.incoming_threads(since) if hasattr(gmail, "incoming_threads") else None
        suspects = None
        if hasattr(gmail, "bounce_mentions"):
            suspects = set()
            emails = [c.email for c in waiting]
            groups = [emails[i : i + 20] for i in range(0, len(emails), 20)]
            for group, mentioned in zip(groups, gmail.bounce_mentions(groups, since), strict=True):
                if mentioned:
                    suspects.update(group)
        threads = _read_threads(
            gmail, [c.thread_id for c in waiting if incoming is None or c.thread_id in incoming]
        )
        for c in waiting:
            could_bounce = suspects is None or c.email in suspects
            if could_bounce and gmail.bounces_for(c.email, self._emailed_since(c)):
                c.status = "bounced"
            elif (incoming is None or c.thread_id in incoming) and any(
                _is_reply(h, gmail.address) for h in threads[c.thread_id]
            ):
                c.status = "replied"
            else:
                continue
            changed[c.status].append(c.email)
        self._mark_unanswered(gmail, threads)
        self.store.save()
        return changed

    def _mark_unanswered(self, gmail: Any, read: dict[str, list[dict[str, str]]]) -> None:
        """Note who wrote last in each replied thread: them or you."""
        replied = [c for c in self.store.contacts.values() if c.status == "replied" and c.thread_id]
        unread = [c.thread_id for c in replied if c.thread_id not in read]
        threads = {**read, **_read_threads(gmail, unread)}
        for c in replied:
            messages = threads.get(c.thread_id)
            if not messages:
                continue  # deleted from Gmail: leave it as it was
            real = [
                h
                for h in messages
                if address_of(h.get("from", "")) == gmail.address or _is_reply(h, gmail.address)
            ]
            waiting = bool(real) and _is_reply(real[-1], gmail.address)
            c.answer_since = _sent_date(real[-1]).isoformat() if waiting else ""

    def _emailed_since(self, c: Contact) -> str:
        """The day before we last emailed them, so old bounce notices are ignored."""
        last = c.last_sent
        if not last and c.follow_up_on:
            days = self.tracks.get(c.track, {}).get("followup_days", 7)
            last = (date.fromisoformat(c.follow_up_on) - timedelta(days=days)).isoformat()
        return (date.fromisoformat(last) - timedelta(days=1)).isoformat() if last else ""

    def send(self, batch_id: str, gmail: Any, today: date | None = None) -> dict[str, Any]:
        """Send exactly the approved drafts, one at a time with a pause between."""
        today = today or date.today()
        batch = self.batch(batch_id)
        if not batch["approved"]:
            raise PermissionError(
                f"Batch {batch_id} is not approved. Read it, then run: "
                f"python -m outreach.cli approve {batch_id}"
            )
        self.sync(gmail, today)
        config = self.track(batch["track"])
        sent, skipped, failed = [], [], []
        for draft in list(batch["drafts"]):
            c = self.store.contacts.get(draft["email"])
            # Re-check now: a reply or another batch may have changed things.
            if c is None or c not in self.due(
                batch["track"], follow_up=batch["follow_up"], today=today
            ):
                skipped.append(draft["email"])
                batch["drafts"].remove(draft)
                continue
            try:
                message_id, thread_id, rfc_id = gmail.send(
                    c.email,
                    draft["subject"],
                    draft["body"],
                    attachment="" if batch["follow_up"] else config.get("attachment", ""),
                    thread_id=c.thread_id if batch["follow_up"] else "",
                    in_reply_to=c.message_id if batch["follow_up"] else "",
                )
            except Exception as exc:  # noqa: BLE001 - report and continue
                failed.append(f"{c.email}: {exc}")
                continue
            # Record before anything else can fail, so a rerun never double-sends.
            c.status, c.thread_id, c.message_id = "sent", thread_id, rfc_id
            c.subject, c.last_sent = draft["subject"], today.isoformat()
            c.followups_sent += 1 if batch["follow_up"] else 0
            c.follow_up_on = (today + timedelta(days=config.get("followup_days", 7))).isoformat()
            self.store.log.append({"date": today.isoformat(), "email": c.email})
            batch["drafts"].remove(draft)
            self.store.save()
            sent.append(c.email)
            try:
                for label in _labels(config, c):
                    gmail.add_label(message_id, label)
            except Exception as exc:  # noqa: BLE001 - the email is already sent
                failed.append(f"{c.email}: sent, but labelling failed: {exc}")
            time.sleep(self.delay)
        self.store.save()
        return {
            "sent": sent,
            "skipped": skipped,
            "failed": failed,
            "still_waiting": len(batch["drafts"]),
        }

    def import_label(self, gmail: Any, track: str, label: str, segment: str = "") -> int:
        """Record people you already emailed, so they are never emailed twice."""
        config, added = self.track(track), 0
        known = {c.thread_id for c in self.store.contacts.values()}
        new = [i for i in gmail.threads_with_label(label) if i not in known]
        for thread_id, messages in _read_threads(gmail, new).items():
            mine = [h for h in messages if address_of(h.get("from", "")) == gmail.address]
            if not mine:
                continue
            last = _sent_date(mine[-1])
            for email in recipients_of(mine[0].get("to", ""))[:1]:
                replied = any(_is_reply(h, gmail.address) for h in messages)
                added += self.store.add(
                    Contact(
                        email=email,
                        track=track,
                        segment=segment,
                        status="replied" if replied else "sent",
                        thread_id=thread_id,
                        message_id=mine[0].get("message-id", ""),
                        subject=mine[0].get("subject", ""),
                        followups_sent=len(mine) - 1,
                        follow_up_on=(
                            last + timedelta(days=config.get("followup_days", 7))
                        ).isoformat(),
                    )
                )
        self.store.save()
        return added

    def status(self, today: date | None = None) -> dict[str, Any]:
        """Counts per track and follow-ups due."""
        today = today or date.today()
        tracks = {}
        for name in self.tracks:
            counts: dict[str, int] = {}
            for c in self.store.contacts.values():
                if c.track == name:
                    counts[c.status] = counts.get(c.status, 0) + 1
            tracks[name] = {
                "counts": counts,
                "follow_ups_due": len(self.due(name, follow_up=True, today=today)),
            }
        return {"tracks": tracks}


def _read_threads(gmail: Any, ids: list[str]) -> dict[str, list[dict[str, str]]]:
    """Several threads at once where the mail client can, one by one where it cannot."""
    if hasattr(gmail, "read_threads"):
        return gmail.read_threads(ids)
    return {i: gmail.thread(i) for i in ids}


def _sent_date(headers: dict[str, str]) -> date:
    """Date of a message, or today if the header is unreadable."""
    try:
        return parsedate_to_datetime(headers["date"]).date()
    except (KeyError, TypeError, ValueError):
        return date.today()


def _is_reply(headers: dict[str, str], me: str) -> bool:
    """A message from someone else that is not an automatic reply."""
    sender = address_of(headers.get("from", ""))
    automatic = headers.get("auto-submitted", "no").lower() != "no"
    daemon = sender.startswith(("mailer-daemon", "postmaster"))
    return bool(sender) and sender != me and not automatic and not daemon


def _labels(config: dict[str, Any], contact: Contact) -> list[str]:
    labels = [config["label"]] if config.get("label") else []
    sub = config.get("segments", {}).get(contact.segment, {}).get("label")
    return labels + ([sub] if sub else [])
