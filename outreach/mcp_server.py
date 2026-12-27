"""MCP server. There is deliberately no approve tool."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from outreach import app
from outreach.gmail import Gmail

server = MCPServer("outreach")


@server.tool()
def outreach_status() -> dict[str, Any]:
    """Counts per track, follow-ups due and sends left today."""
    return app.engine().status()


@server.tool()
def add_contact(
    email: str, track: str, name: str = "", company: str = "", segment: str = "", notes: str = ""
) -> str:
    """Track a new contact. Notes must be true facts about them."""
    added = app.engine().add_contact(
        email=email,
        track=track,
        name=name,
        company=company,
        segment=segment,
        notes=notes,
    )
    return "Added" if added else "Already tracked, not added"


@server.tool()
def check_contacted(email: str) -> dict[str, Any]:
    """Whether this address was already emailed, and its status."""
    contact = app.engine().store.contacts.get(email.strip().lower())
    return dict(vars(contact)) if contact else {"tracked": False}


@server.tool()
def preview_batch(track: str, follow_up: bool = False, limit: int | None = None) -> dict[str, Any]:
    """Draft a batch. Returns the first draft in full and every recipient. Sends nothing."""
    result = app.engine().preview(track, follow_up=follow_up, limit=limit, writer=app.writer())
    drafts = result["drafts"]
    return {
        "batch_id": result["batch_id"],
        "first_draft": drafts[0] if drafts else None,
        "recipients": [{"email": d["email"], "subject": d["subject"]} for d in drafts],
        "problems": result["problems"],
        "next_step": f"The user must run: python -m outreach.cli approve {result['batch_id']}",
    }


@server.tool()
def show_draft(batch_id: str, email: str) -> dict[str, str]:
    """Read one draft from a batch."""
    for draft in app.engine().batch(batch_id)["drafts"]:
        if draft["email"] == email.lower():
            return draft
    raise ValueError("That address is not in the batch")


@server.tool()
def send_batch(batch_id: str) -> dict[str, Any]:
    """Send a batch the user approved in their terminal. Refuses otherwise."""
    engine = app.engine()
    if not engine.batch(batch_id)["approved"]:
        raise PermissionError(f"Not approved. Run: python -m outreach.cli approve {batch_id}")
    return engine.send(batch_id, Gmail(app.home()))


@server.tool()
def sync_replies() -> dict[str, list[str]]:
    """Mark who replied or bounced, so they are not followed up."""
    return app.engine().sync(Gmail(app.home()))


@server.tool()
def mark_contact(email: str, status: str) -> str:
    """Set status, for example opted_out or closed."""
    app.engine().set_status(email, status)
    return "Updated"


def main() -> None:
    """Run over stdio."""
    server.run()


if __name__ == "__main__":
    main()
