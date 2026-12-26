"""Интеграционные тесты на изолированном кластере PostgreSQL 16 под Linux."""

import asyncio
import json
import os
import socket
import subprocess
import tempfile
from datetime import date, timedelta
from pathlib import Path
from secrets import token_urlsafe

import httpx
import psycopg

from api import create_api
from openlibrary import OpenLibrary
from pg_access import ROLES, settings
from repository import STATUSES, Expired, Repository
from setup_db import install
from test_unit import fixture


def check_pgadmin(owner):
    checks = Path(__file__).with_name("sql") / "check.sql"
    with psycopg.connect(**owner, autocommit=True) as db:
        cursor = db.execute(checks.read_text(encoding="utf-8"))
        results = []
        while True:
            if cursor.description:
                results.append(cursor.fetchall())
            if not cursor.nextset():
                break
        assert len(results) == 6
        assert len(results[1]) == 2 and len(results[2]) == 2
        assert results[4][0]["policyname"] == "own_entries"
        assert results[5] == [{"current_user": "book_app", "reader": None, "visible_entries": 0}]


async def scenario(repo, owner):
    remote = OpenLibrary()
    remote.fetch = fixture
    app = create_api(repo, remote)

    def client():
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", trust_env=False
        )

    async def sign(c, path, data):
        r = await c.post(path, json=data)
        assert r.status_code in (200, 201), r.text
        assert set(r.json()) == {"token", "name"}
        token = r.json()["token"]
        c.headers["Authorization"] = "Bearer " + token
        return repo.authenticate(token)

    creds = {"name": "О'Коннор", "password": token_urlsafe(27)}
    second = {"name": "Читатель", "password": token_urlsafe(27)}
    async with client() as a, client() as b:
        assert (await a.get("/library")).status_code == 401
        assert (await a.post("/register", json={**creds, "user_id": 23})).status_code == 422
        user = await sign(a, "/register", creds)
        assert repo.account(creds["name"])["password_hash"].startswith("$argon2id$")
        assert (await b.post("/register", json={**creds, "name": creds["name"].upper()})).status_code == 409
        assert (await b.post("/login", json={**creds, "password": token_urlsafe(24)})).status_code == 401
        assert (await b.post("/login", json=creds)).status_code == 409
        other = await sign(b, "/register", second)
        assert (await a.get("/library")).json() == []
        assert "Роман" in (await b.get("/references")).json()["genres"]
        print("OK 1. Регистрация, хеширование, дубликат, неверный пароль, два сеанса")
        assert (await a.get("/search", params={"q": "Автор"})).status_code == 200
        details = (await a.get("/works/OL10W?author_index=1")).json()
        assert details["author"] == "Автор Б"
        entry = {
            "status": STATUSES[2],
            "rating": 4,
            "finished_on": "2025-02-01",
            "review": "Запись О'Коннора",
        }
        body = {"work_key": "OL10W", "genre": "Роман", "author_index": 1, "entry": entry}
        r = await a.post("/library", json=body)
        assert r.status_code == 201, r.text
        bid = r.json()["id"]
        path = "/library/" + str(bid)
        saved = (await a.get("/library", params={"genre": "Роман", "status": STATUSES[2]})).json()
        assert len(saved) == 1 and saved[0]["genre"] == "Роман" and saved[0]["status"] == STATUSES[2]
        assert "genre_id" not in saved[0] and "status_id" not in saved[0]
        assert (await a.get("/library", params={"status": STATUSES[1]})).json() == []
        with psycopg.connect(**owner) as db:
            keys = db.execute(
                """SELECT b.genre_id,g.name AS genre,l.status_id,s.name AS status
                   FROM books b JOIN genres g ON g.id=b.genre_id
                   JOIN library_entries l ON l.book_id=b.id
                   JOIN reading_statuses s ON s.id=l.status_id
                   WHERE b.id=%s""",
                (bid,),
            ).fetchone()
            assert isinstance(keys["genre_id"], int) and keys["genre"] == "Роман"
            assert keys["status_id"] == 3 and keys["status"] == STATUSES[2]
        assert (await a.post("/library", json=body)).status_code == 409
        assert (await a.get("/catalog", params={"q": "ПЕРВАЯ"})).json()[0]["review"] == entry["review"]
        assert (await b.get("/catalog")).json()[0]["review"] is None
        assert (await b.get("/library")).json() == []
        assert (await b.put(path, json=entry)).status_code == 404
        assert (await b.delete(path)).status_code == 404
        assert (
            await b.post("/library", json={"book_id": bid, "entry": {"status": STATUSES[0]}})
        ).status_code == 201
        assert (await b.get("/library")).json()[0]["rating"] is None
        assert (await b.get("/statistics")).json()["count"] == 0
        print("OK 2. Общая книга, разные личные поля. Проверены чтение, изменение и удаление")
        for bad in [
            {"rating": 0},
            {"rating": 6},
            {"rating": 2.5},
            {"finished_on": "0001-01-01"},
            {"finished_on": str(date.today() + timedelta(days=1))},
            {"review": "X" * 5001},
            {"status": "Читаю"},
            {"user_id": other.id},
        ]:
            assert (await a.put(path, json={**entry, **bad})).status_code == 422
        assert (await a.put(path, json={**entry, "rating": 5})).status_code == 200
        result = (await a.get("/statistics?start=2025-02-01&end=2025-02-01")).json()
        assert (result["count"], result["pages"], result["average"]) == (1, 50, 5)
        assert result["months"] == {"2025-02": 1} and result["genres"] == {"Роман": 1}
        assert (await a.get("/statistics?start=1899-12-31")).status_code == 422
        assert (await a.get("/rating")).json()[0]["difference"] == 0.75
        assert (await b.get("/rating")).json()[0]["difference"] is None
        assert (await a.get("/rating?sort=bad")).status_code == 422
        from unittest.mock import Mock

        from refresh_ratings import refresh

        with psycopg.connect(**owner) as db:
            db.execute("UPDATE books SET external_rating=NULL,external_votes=NULL")
        assert (await a.get("/rating")).json() == []
        assert (await b.get("/rating?mode=personal")).json() == []
        personal = (await a.get("/rating?mode=personal&minimum=5")).json()
        assert len(personal) == 1 and personal[0]["rating"] == 5 and personal[0]["difference"] is None
        fake = Mock()
        fake.score.side_effect = [(4.25, 27), None]
        assert refresh(owner, fake) == [1, 0, 0]
        assert refresh(owner, fake) == [0, 1, 0]
        assert (await a.get("/rating")).json()[0]["difference"] == 0.75
        assert (await a.get("/library")).json()[0]["review"] == entry["review"]
        print("OK 3. Даты, проверка ввода, рейтинг, фильтры, статистика")
        with repo.connect(user) as db:
            assert [r["user_id"] for r in db.execute("SELECT * FROM library_entries")] == [user.id]
            assert not db.execute(
                "UPDATE library_entries SET rating=1 WHERE user_id=%s", (other.id,)
            ).rowcount
            assert not db.execute("DELETE FROM library_entries WHERE user_id=%s", (other.id,)).rowcount
        with repo.connect(other) as db:
            assert (
                db.execute(
                    "SELECT * FROM reading_summary(%s,%s,%s)", (user.id, "2020-01-01", "2030-01-01")
                ).fetchone()["total"]
                == 0
            )
        for role, stmt in [
            ("book_app", "SELECT password_hash FROM users"),
            ("book_app", "SELECT * FROM app_sessions"),
            ("book_app", "DELETE FROM books"),
            ("book_auth", "SELECT password_hash FROM users"),
            ("book_auth", "SELECT * FROM library_entries"),
        ]:
            try:
                with psycopg.connect(**repo._configs[role]) as db:
                    db.execute(stmt)
            except psycopg.errors.InsufficientPrivilege:
                pass
            else:
                raise AssertionError("Лишние права у " + role)
        with psycopg.connect(**repo._configs["book_app"]) as db:
            assert not db.execute("SELECT * FROM library_entries").fetchall()
        try:
            with repo.connect(other) as db:
                db.execute("CALL add_entry(%s,%s,%s,%s,%s,%s)", (user.id, bid, STATUSES[0], None, "", None))
        except psycopg.errors.InsufficientPrivilege:
            pass
        else:
            raise AssertionError("БД разрешила запись за другого читателя")
        check_pgadmin(owner)
        print("OK 4. Прямые запросы без фильтра, RLS, права на таблицы и процедуры, sql/check.sql")
        assert (await b.delete(path)).status_code == 200
        assert (await b.get("/catalog")).json()[0]["id"] == bid
        assert (await a.post("/logout")).status_code == 200
        assert (await a.get("/library")).status_code == 401
        try:
            repo.rows(user)
        except Expired:
            pass
        else:
            raise AssertionError("Старый ключ продолжает действовать")
        await sign(a, "/login", creds)
        assert (await a.get("/library")).json()[0]["rating"] == 5
        with psycopg.connect(**owner) as db:
            assert db.execute("SELECT last_login_at FROM users WHERE id=%s", (user.id,)).fetchone()[
                "last_login_at"
            ]
            db.execute("DELETE FROM users WHERE id=%s", (user.id,))
            assert db.execute("SELECT count(*) n FROM books").fetchone()["n"] == 1
            assert db.execute("SELECT count(*) n FROM library_entries").fetchone()["n"] == 0
        assert (await a.get("/library")).status_code == 401
        logs = [json.loads(p.read_text(encoding="utf-8")) for p in repo.journal.root.rglob("*.json")]
        changed = next(log for log in logs if log["user_id"] == user.id and log["events"])
        assert changed["reason"] == "logout"
        assert [e["action"] for e in changed["events"]] == ["INSERT", "UPDATE"]
        assert changed["events"][1]["old"]["rating"] == 4
        assert changed["events"][1]["new"]["rating"] == 5
        assert any(e["action"] == "DELETE" for log in logs for e in log["events"])
        assert "review" not in json.dumps(logs)
        print("OK 5. Выход, повторный вход, удаление аккаунта владельцем, сохранность каталога")


def check(params):
    port = params["port"]
    secrets = {r: token_urlsafe(26) for r in ROLES}

    def initialize():
        install(port, params["password"], user=params["user"], request_secrets=lambda owner: secrets)

    initialize()
    try:
        initialize()
    except SystemExit as exc:
        assert "уже существует" in str(exc)
    else:
        raise AssertionError("Повторная установка не заблокирована")
    configs = {r: settings(port, r, secrets[r]) for r in ROLES}
    with tempfile.TemporaryDirectory() as logs:
        asyncio.run(scenario(Repository(configs, logs), settings(port, params["user"], params["password"])))


def main():
    if not __debug__ or os.name != "posix":
        raise SystemExit("Используйте Linux без флага -O.")
    with tempfile.TemporaryDirectory() as work:
        root = Path(work) / "cluster"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        settings = dict(
            host="127.0.0.1",
            port=port,
            user="test_owner",
            dbname="postgres",
            password=token_urlsafe(27),
            require_auth="scram-sha-256",
        )
        subprocess.run(
            [
                "initdb",
                "-D",
                root,
                "-U",
                "test_owner",
                "-A",
                "scram-sha-256",
                "--pwfile=/dev/stdin",
                "--no-locale",
                "-E",
                "UTF8",
            ],
            input=(settings["password"] + "\n").encode(),
            stdout=subprocess.DEVNULL,
            check=True,
        )
        subprocess.run(
            [
                "pg_ctl",
                "-D",
                root,
                "-l",
                root / "log",
                "-o",
                "-h 127.0.0.1 -p " + str(port) + " -c unix_socket_directories=''",
                "start",
            ],
            check=True,
        )
        try:
            check(settings)
        finally:
            subprocess.run(["pg_ctl", "-D", root, "-m", "fast", "stop"], check=True)


if __name__ == "__main__":
    main()
