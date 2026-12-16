import json
import logging
from pathlib import Path

log = logging.getLogger("amaya.sticky")

FILE_PATH = Path(__file__).parent / "stickyMessages.json"
STICKY_NONCE = "sticky:"


def load_sticky_data() -> dict:
    if not FILE_PATH.exists():
        return {}
    return json.loads(FILE_PATH.read_text(encoding="utf-8") or "{}")


def sticky_for_refresh(channel_id: int, after_id: int | None) -> dict | None:
    """Skip late events already covered by a newer sticky in this channel."""
    try:
        sticky = load_sticky_data().get(str(channel_id))
        if not sticky or (after_id is not None and int(sticky.get("messageId") or 0) >= after_id):
            return None
        return sticky
    except (OSError, ValueError, TypeError, AttributeError):
        # An unreadable sticky file shouldn't break the feature that sent a message.
        log.exception("Could not read sticky for channel %s", channel_id)
        return None


def save_sticky_data(data: dict) -> None:
    tmp = FILE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(FILE_PATH)
