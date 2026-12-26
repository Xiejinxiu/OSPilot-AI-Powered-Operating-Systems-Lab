"""Leaf helpers for lab-session state."""

from ...models import LabSession


def clear_terminal_ticket(session: LabSession) -> None:
    session.terminal_ticket_hash = None
    session.terminal_ticket_expires_at = None
    session.terminal_ticket_consumed_at = None
