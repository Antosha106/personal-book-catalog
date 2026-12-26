"""Явное обновление общих оценок владельцем без изменения прав book_app."""

import psycopg

from openlibrary import Offline, OpenLibrary
from pg_access import ask, port_number, problem, settings


def refresh(config, remote):
    with psycopg.connect(**config, autocommit=True) as db:
        if (
            db.execute(
                "SELECT obj_description('public.library_entries'::regclass,'pg_class') AS v"
            ).fetchone()["v"]
            != "book_catalog/0.5.1"
        ):
            raise SystemExit("Нужна схема каталога 0.5.1.")
        books = db.execute("SELECT work_key FROM public.books ORDER BY id").fetchall()
        counts = [0, 0, 0]
        for i, row in enumerate(books, 1):
            key = row["work_key"]
            try:
                score = remote.score(key)
            except Offline:
                counts[2] += 1
                msg = "не удалось получить ответ"
            else:
                if score:
                    db.execute(
                        "UPDATE public.books SET external_rating=%s, external_votes=%s WHERE work_key=%s",
                        (*score, key),
                    )
                    counts[0] += 1
                    msg = f"{score[0]:.2f} из 5, голосов {score[1]}"
                else:
                    counts[1] += 1
                    msg = "нет оценок"
            print(f"{i}/{len(books)}  {key}  {msg}")
        print("Обновлено: %d. Без оценок: %d. Ошибок: %d." % tuple(counts))
        return counts


if __name__ == "__main__":
    print("Обновление оценок Open Library в book_catalog. Пустые ответы не затирают оценки.")
    config = settings(port_number(), "postgres", ask("Пароль postgres"))
    try:
        refresh(config, OpenLibrary())
    except psycopg.Error as error:
        raise SystemExit(problem(error, "postgres")) from None
