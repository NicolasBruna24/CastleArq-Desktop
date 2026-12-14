"""Display persisted UTC timestamps in the desktop session's local timezone."""
from datetime import datetime, timezone


def local_history_time(value: str) -> str:
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return "Fecha no disponible"
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone().strftime("%Y-%m-%d %H:%M %Z").rstrip()
