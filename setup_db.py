"""Однократная установка в новую локальную базу. Действующие роли и базы не меняются."""

import psycopg
from psycopg import sql

from pg_access import DATABASE, ROLES, ROOT, ask, port_number, problem, settings, verify


def check_free(db):
    if db.info.server_version < 160000:
        raise SystemExit("Для проекта нужен PostgreSQL 16 или новее. Проверьте порт в settings.ini.")
    if db.execute("SELECT 1 FROM pg_database WHERE datname=%s", (DATABASE,)).fetchone():
        raise SystemExit(
            "База book_catalog уже существует. Она не изменена. Если это версия 0.4.0, 0.4.1 или 0.5.0, запустите update.bat. Иначе см. README.md."
        )
    found = db.execute("SELECT rolname FROM pg_roles WHERE rolname IN (%s,%s)", ROLES).fetchall()
    if found:
        raise SystemExit(
            "Уже существуют роли "
            + ", ".join(r["rolname"] for r in found)
            + ". Ничего не изменено. См. README.md."
        )


def choose_secrets(owner):
    passwords = {}
    for role in ROLES:
        while True:
            secret = ask("Придумайте пароль для " + role + " (минимум 10 символов)")
            if len(secret) < 10 or not secret.strip() or secret in [owner, *passwords.values()]:
                print("Укажите другой пароль длиной от 10 символов. Пароли должны различаться.")
            elif secret != ask("Повторите пароль " + role):
                print("Ввод не совпал.")
            else:
                passwords[role] = secret
                break
    return passwords


def install(port, owner, *, user="postgres", request_secrets=choose_secrets):
    schema = (ROOT / "sql/schema.sql").read_text(encoding="utf-8")
    config = settings(port, user, owner, "postgres")
    with psycopg.connect(**config, autocommit=True) as db:
        check_free(db)
        secrets = request_secrets(owner)
        check_free(db)
        db.execute("CREATE DATABASE book_catalog WITH TEMPLATE template0 ENCODING 'UTF8'")
    config["dbname"] = DATABASE
    try:
        with psycopg.connect(**config) as db:
            for role in ROLES:
                # Клиент вычисляет верификатор SCRAM. Исходный пароль в текст SQL не включается.
                verifier = db.pgconn.encrypt_password(
                    secrets[role].encode(), role.encode(), b"scram-sha-256"
                ).decode()
                db.execute(
                    sql.SQL(
                        "CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}"
                    ).format(sql.Identifier(role), sql.Literal(verifier))
                )
            db.execute(schema)
    except psycopg.Error:
        print("База создана, но установка схемы не завершилась. Данные не удалялись. См. README.md.")
        raise
    print("Схема установлена. Проверяю подключения под служебными ролями.")
    for role in ROLES:
        try:
            verify(settings(port, role, secrets[role]))
        except psycopg.Error as error:
            raise SystemExit(
                problem(error, role) + " Для повторной проверки используйте check.bat."
            ) from None


def main():
    port = port_number()
    print("Установка каталога 0.5.1 · PostgreSQL · 127.0.0.1:" + str(port))
    print("Будут созданы новая база book_catalog и две роли book_auth, book_app.")
    print("Ввод скрыт. Пароли в файлы программы не записываются.")
    try:
        install(port, ask("Пароль postgres, заданный в установщике PostgreSQL"))
    except psycopg.Error as exc:
        raise SystemExit(problem(exc, "postgres")) from None
    print("Готово. Запустите start.bat. В pgAdmin обновите Databases через Refresh.")


if __name__ == "__main__":
    main()
