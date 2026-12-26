"""Builds the engine from files in OUTREACH_HOME (default: current folder)."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

from outreach.compose import Writer, claude_writer, load_tracks
from outreach.engine import DEFAULT_DAILY_CAP, Engine
from outreach.store import Store


def home() -> Path:
    """Folder holding private files: state, tracks and Gmail credentials."""
    return Path(os.getenv("OUTREACH_HOME", ".")).expanduser()


def engine() -> Engine:
    """Load the engine."""
    load_dotenv(home() / ".env")
    return Engine(
        Store(home() / "state.json"),
        load_tracks(home() / "tracks.json"),
        daily_cap=int(os.getenv("DAILY_CAP", str(DEFAULT_DAILY_CAP))),
    )


def writer() -> Writer | None:
    """Claude writer when an API key is set."""
    load_dotenv(home() / ".env")
    if not os.getenv("ANTHROPIC_API_KEY"):
        return None
    return claude_writer(os.getenv("MODEL", "claude-sonnet-4-6"))
