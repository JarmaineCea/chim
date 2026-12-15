import json
import logging
from pathlib import Path

log = logging.getLogger("amaya.sticky")

FILE_PATH = Path(__file__).parent / "stickyMessages.json"


def load_sticky_data() -> dict:
    if not FILE_PATH.exists():
        return {}
    return json.loads(FILE_PATH.read_text(encoding="utf-8") or "{}")


def save_sticky_data(data: dict) -> None:
    tmp = FILE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(FILE_PATH)
