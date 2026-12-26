"""Локальный журнал действий. Отдельная папка для каждого читателя."""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from uuid import uuid4


def now():
    return datetime.now(timezone.utc).isoformat()


class Journal:
    def __init__(self, root=None):
        self.root = Path(root) if root else Path(__file__).with_name("logs")
        self.lock = Lock()

    def write(self, user, action, **details):
        # Сбой записи журнала не должен отменять уже сохранённую книгу.
        with self.lock:
            try:
                self._write(user, action, details)
            except (OSError, ValueError, KeyError, TypeError):
                logging.warning("Не удалось обновить журнал. Проверьте папку logs.")

    def _write(self, user, action, details):
        folder = self.root / str(user.id)
        path = folder / (user.log_id + ".json")
        if action == "login":
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            data = dict(user_id=user.id, started_at=now(), ended_at=None, events=[])
        else:
            data = json.loads(path.read_text(encoding="utf-8"))
            if action in ("logout", "timeout"):
                data.update(ended_at=now(), reason=action)
            else:
                data["events"].append(dict(time=now(), action=action, **details))
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)
        if action == "login":
            files = sorted(folder.glob("session_*.json"), reverse=True)
            for old in files[10:]:
                old.unlink()


def log_id():
    return "session_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f_") + uuid4().hex[:8]
