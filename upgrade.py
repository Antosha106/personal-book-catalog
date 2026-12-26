"""Обновление установленного каталога. Содержимое полок не меняется."""

import psycopg

from pg_access import ROOT, ask, port_number, settings


def upgrade(config):
    with psycopg.connect(**config) as db:
        version = db.execute(
            "SELECT obj_description('public.library_entries'::regclass, 'pg_class') AS v"
        ).fetchone()["v"]
        if version == "book_catalog/0.5.1":
            return "База уже обновлена."
        if version == "book_catalog/0.4.0":
            db.execute((ROOT / "sql/upgrade.sql").read_text(encoding="utf-8"))
        elif version != "book_catalog/0.5.0":
            raise SystemExit("Неизвестная версия базы. Изменения не внесены.")
        db.execute((ROOT / "sql/upgrade_ids.sql").read_text(encoding="utf-8"))
    return "База обновлена. Теперь запустите start.bat."


if __name__ == "__main__":
    print("Остановите старый сервер. Сеансы будут закрыты, книги и учётные записи сохранятся.")
    try:
        print(upgrade(settings(port_number(), "postgres", ask("Пароль postgres"))))
    except psycopg.Error as error:
        raise SystemExit("Проверьте порт, пароль postgres и версию базы. Код ошибки: " + str(error.sqlstate))
