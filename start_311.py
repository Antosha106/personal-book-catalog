"""Подготовить окружение и передать ввод непосредственно нужному процессу."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".venv311"
PYTHON = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
STAMP = ENV / ".dependencies"
TARGETS = {
    "setup": "setup_db.py",
    "update": "upgrade.py",
    "start": "main.py",
    "check": "pg_access.py",
    "refresh": "refresh_ratings.py",
}


def main():
    if sys.version_info[:2] != (3, 11):
        raise SystemExit("Нужен Python 3.11. Проверьте команду py -3.11 --version")
    os.chdir(ROOT)
    action = sys.argv[1] if len(sys.argv) > 1 else "start"
    if action not in TARGETS:
        raise SystemExit("Допустимы setup, update, start, check, refresh.")
    for name in (
        *TARGETS.values(),
        "sql/schema.sql",
        "sql/upgrade.sql",
        "sql/upgrade_ids.sql",
        "journal.py",
        "account.py",
        "library_view.py",
        "search_view.py",
        "statistics_view.py",
        "rating_view.py",
        "book_form.py",
        "widgets.py",
        "settings.ini",
        "requirements.txt",
        "api.py",
        "repository.py",
        "openlibrary.py",
        "style.css",
    ):
        if not (ROOT / name).is_file():
            raise SystemExit("Распакуйте архив целиком. Отсутствует " + name)
    os.environ.update(PYTHONUTF8="1", PYTHONUNBUFFERED="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    print("Каталог книг 0.5.1 · Python " + sys.version.split()[0], flush=True)
    if not PYTHON.is_file():
        print("Создаю окружение .venv311…", flush=True)
        subprocess.run([sys.executable, "-m", "venv", str(ENV)], check=True)
    digest = hashlib.sha256(Path("requirements.txt").read_bytes()).hexdigest()
    if not STAMP.exists() or STAMP.read_text() != digest:
        print("Устанавливаю зависимости. Нужен интернет.", flush=True)
        subprocess.run([str(PYTHON), "-m", "pip", "install", "-r", "requirements.txt"], check=True)
        STAMP.write_text(digest)
    return subprocess.call([str(PYTHON), "-X", "utf8", TARGETS[action]])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
    except subprocess.CalledProcessError:
        raise SystemExit("Не удалось подготовить Python. Проверьте подключение и сообщения pip выше.")
    except OSError as exc:
        raise SystemExit("Ошибка доступа к файлам. Распакуйте в свою папку с правом записи. " + str(exc))
