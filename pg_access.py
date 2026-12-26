"""Локальный PostgreSQL. У приложения нет учётных данных владельца базы."""

import sys
import warnings
from configparser import ConfigParser, Error
from getpass import GetPassWarning, getpass
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parent
DATABASE = "book_catalog"
ROLES = ("book_auth", "book_app")


def port_number():
    cfg = ConfigParser(interpolation=None)
    try:
        cfg.read(ROOT / "settings.ini", encoding="utf-8-sig")
        port = cfg.getint("postgresql", "port")
        if not 1 <= port <= 65535:
            raise ValueError
        return port
    except (ValueError, Error, OSError) as exc:
        raise SystemExit("Проверьте port в settings.ini. Обычно 5432.") from exc


def ask(prompt):
    if not sys.stdin.isatty():
        raise SystemExit("Для скрытого ввода откройте батник в обычной консоли.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            value = getpass(prompt + " > ")
        except (GetPassWarning, EOFError):
            raise SystemExit("Невозможно безопасно ввести пароль. Используйте обычную консоль.") from None
    if not value:
        raise SystemExit("Пароль не введён.")
    return value


def settings(port, role, secret, database=DATABASE):
    return dict(
        host="127.0.0.1",
        hostaddr="127.0.0.1",
        port=port,
        user=role,
        password=secret,
        dbname=database,
        application_name="book_catalog",
        require_auth="scram-sha-256",
        connect_timeout=5,
        client_encoding="UTF8",
        row_factory=dict_row,
        options="-c search_path=pg_catalog,public -c datestyle=ISO,MDY -c statement_timeout=15000 -c lock_timeout=5000",
    )


def problem(error, role):
    code = error.sqlstate or ""
    line = str(error).lower()
    if code in {"28P01", "28000"} or "password authentication" in line or "парол" in line:
        return "Не удалось войти как " + role + ". Проверьте пароль и раскладку клавиатуры."
    if code == "3D000" or "does not exist" in line or "не существует" in line:
        return "Проверьте базу book_catalog и роли. Для новой установки запустите setup.bat."
    if isinstance(error, psycopg.OperationalError):
        return (
            "Нет подключения как "
            + role
            + ". Проверьте службу PostgreSQL 16, порт в settings.ini, пароль и вход SCRAM-SHA-256."
        )
    return "Проверьте версию схемы и права " + role + ". Код PostgreSQL " + (code or "не указан") + "."


def verify(config):
    role = config["user"]
    with psycopg.connect(**config) as db:
        row = db.execute("""SELECT current_database() AS name, current_user AS role,
                 current_setting('server_version') AS version,
                 rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication
                    OR pg_has_role(current_user, c.relowner, 'MEMBER')
                    OR EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid) AS excessive,
                 c.relrowsecurity AND c.relforcerowsecurity AND EXISTS
                  (SELECT FROM pg_policy WHERE polrelid=c.oid AND polname='own_entries') AS protected,
                 obj_description(c.oid, 'pg_class') AS schema_version
                 FROM pg_roles r, pg_class c
                 WHERE r.rolname=current_user AND c.oid='public.library_entries'::regclass""").fetchone()
        if (
            not row
            or row["name"] != DATABASE
            or row["role"] != role
            or row["schema_version"] != "book_catalog/0.5.1"
        ):
            raise SystemExit("Нужна база book_catalog со схемой 0.5.1. Для 0.4.x и 0.5.0 запустите update.bat.")
        if row["excessive"] or not row["protected"]:
            raise SystemExit("Проверьте полномочия роли " + role + " и политику own_entries.")
        if role == "book_auth":
            db.execute("SELECT id FROM lookup_login(NULL)")
            db.execute("SELECT expires_at FROM app_sessions LIMIT 0")
        else:
            db.execute("SELECT set_config('catalog.session_key','',true)")
            status = db.execute("""SELECT reader_id() IS NULL AND NOT EXISTS (SELECT FROM library_entries) AS isolated,
                            (SELECT count(*) FROM genres) AS genres,
                            (SELECT count(*) FROM reading_statuses) AS statuses""").fetchone()
            if not status["isolated"] or status["statuses"] != 3:
                raise SystemExit("Проверка изоляции записей или справочника статусов не пройдена.")
        print("OK · PostgreSQL", row["version"], "·", row["name"], "·", role)


def connections():
    port = port_number()
    print("Подключение к 127.0.0.1:" + str(port) + "/" + DATABASE)
    print("Введите два служебных пароля, заданных при установке. Ввод скрыт.")
    configs = {}
    for role in ROLES:
        for attempt in range(3):
            config = settings(port, role, ask("Пароль " + role))
            try:
                verify(config)
                configs[role] = config
                break
            except psycopg.Error as error:
                print(problem(error, role))
                if not isinstance(error, psycopg.OperationalError) or attempt == 2:
                    raise SystemExit("Если база ещё не создана, сначала запустите setup.bat.") from None
    return configs


if __name__ == "__main__":
    connections()
    print(
        "Проверены подключения, версия схемы, справочники и изоляция без сеанса. Для запуска откройте start.bat."
    )
