"""Данные каталога. Один вызов изменения — одна транзакция PostgreSQL."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256
from secrets import token_urlsafe
from threading import Lock
from time import monotonic

import psycopg

from journal import Journal, log_id
from pg_access import connections

MIN_READING_DATE = date(1900, 1, 1)
STATUSES = ("Хочу прочитать", "Читаю", "Прочитано")


class Expired(Exception):
    pass


class Conflict(ValueError):
    pass


class Missing(ValueError):
    pass


@dataclass(frozen=True)
class Reader:
    id: int
    key: str = field(repr=False)
    expires: float
    log_id: str = field(default_factory=log_id)


def period(start, end):
    left = start or MIN_READING_DATE
    right = end or date.today()
    if not MIN_READING_DATE <= left <= right <= date.today():
        raise ValueError("Проверьте границы периода. Допустимы даты с 01.01.1900 по сегодня.")
    return left, right


def personal_fields(status, rating=None, review="", finished_on=None):
    if status not in STATUSES or (status == STATUSES[2]) != (finished_on is not None):
        raise ValueError("Проверьте статус и дату чтения.")
    if finished_on:
        period(None, finished_on)
    if rating is not None and (type(rating) is not int or not 1 <= rating <= 5):
        raise ValueError("Оценка должна быть целым числом от 1 до 5.")
    if len(review) > 5000 or "\x00" in review:
        raise ValueError("Проверьте отзыв. Допустимо до 5000 символов.")
    return status, rating, review.strip(), finished_on


class Repository:
    def __init__(self, configs, log_dir=None):
        self.journal = Journal(log_dir)
        self._deadlines = {}
        self._configs = configs
        self._sessions = {}
        self._lock = Lock()

    @classmethod
    def configured(cls):
        return cls(connections())

    def auth_db(self):
        return psycopg.connect(**self._configs["book_auth"])

    @contextmanager
    def connect(self, user, *, snapshot=False):
        with psycopg.connect(**self._configs["book_app"]) as db:
            if snapshot:
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            # Локальная настройка сбросится после COMMIT или ROLLBACK.
            db.execute("SELECT set_config('catalog.session_key',%s,true)", (user.key,))
            if db.execute("SELECT reader_id() AS id").fetchone()["id"] != user.id:
                raise Expired
            yield db

    def is_active(self, token):
        with self._lock:
            return token in self._sessions

    def sweep(self):
        with self._lock:
            for token, deadline in list(self._deadlines.items()):
                if deadline <= monotonic():
                    user = self._sessions.pop(token)
                    del self._deadlines[token]
                    self.journal.write(user, "timeout")

    def authenticate(self, token):
        self.sweep()
        with self._lock:
            user = self._sessions.get(token)
            if user is None:
                raise Expired
            if self._deadlines[token] - monotonic() > 52:
                return user
        with self.auth_db() as db:
            ok = db.execute(
                "SELECT renew_session(%s) AS ok", (sha256(user.key.encode()).digest(),)
            ).fetchone()["ok"]
        with self._lock:
            if not ok or token not in self._sessions:
                raise Expired
            self._deadlines[token] = min(user.expires, monotonic() + 60)
        return user

    def account(self, name):
        with self.auth_db() as db:
            return db.execute("SELECT * FROM lookup_login(%s)", (name.casefold(),)).fetchone()

    @staticmethod
    def _record_login(db, account):
        if not db.execute(
            "UPDATE users SET last_login_at=CURRENT_TIMESTAMP WHERE id=%s", (account["id"],)
        ).rowcount:
            raise Expired
        db.execute("DELETE FROM app_sessions WHERE expires_at<=CURRENT_TIMESTAMP")
        reader = Reader(account["id"], token_urlsafe(32), monotonic() + 12 * 3600)
        try:
            db.execute(
                "INSERT INTO app_sessions(fingerprint,user_id) VALUES(%s,%s)",
                (sha256(reader.key.encode()).digest(), reader.id),
            )
        except psycopg.Error as error:
            if error.sqlstate == "P0501":
                raise Conflict(
                    "Аккаунт уже открыт. Выйдите в другой вкладке или подождите минуту после её закрытия."
                ) from None
            raise
        return reader

    def _issue(self, reader, name):
        token = token_urlsafe(32)
        self.sweep()
        with self._lock:
            self._sessions[token] = reader
            self._deadlines[token] = monotonic() + 60
        self.journal.write(reader, "login")
        return {"token": token, "name": name}

    def register(self, name, password_hash):
        with self.auth_db() as db:
            account = db.execute(
                """INSERT INTO users(name,login,password_hash) VALUES(%s,%s,%s)
                         ON CONFLICT(login) DO NOTHING RETURNING id,name""",
                (name, name.casefold(), password_hash),
            ).fetchone()
            if not account:
                raise Conflict("Это имя занято.")
            reader = self._record_login(db, account)
        return self._issue(reader, name)

    def login(self, account):
        with self.auth_db() as db:
            reader = self._record_login(db, account)
        return self._issue(reader, account["name"])

    def logout(self, token):
        with self._lock:
            self._deadlines.pop(token, None)
            user = self._sessions.pop(token, None)
        if user:
            with self.auth_db() as db:
                db.execute(
                    "DELETE FROM app_sessions WHERE fingerprint=%s", (sha256(user.key.encode()).digest(),)
                )

            self.journal.write(user, "logout")

    def references(self, user):
        with self.connect(user, snapshot=True) as db:
            return {
                "genres": [r["name"] for r in db.execute("SELECT name FROM genres ORDER BY name")],
                "statuses": [r["name"] for r in db.execute("SELECT name FROM reading_statuses ORDER BY id")],
            }

    def rows(
        self,
        user,
        *,
        personal=False,
        query="",
        field="all",
        genre="",
        author="",
        status="",
        start=None,
        end=None,
        book_id=None,
        work_key=None,
        session=None,
    ):
        statement = """SELECT b.id,b.work_key,b.title,b.author_id,g.name AS genre,b.year,b.pages,b.description,
                 b.cover_id,b.external_rating,b.external_votes,
                 a.name AS author,a.birth_date,a.death_date,a.bio,s.name AS status,l.rating,l.review,
                 l.added_on,l.finished_on FROM books b LEFT JOIN authors a ON a.id=b.author_id
                 LEFT JOIN genres g ON g.id=b.genre_id
                 LEFT JOIN library_entries l ON l.book_id=b.id AND l.user_id=%s
                 LEFT JOIN reading_statuses s ON s.id=l.status_id WHERE TRUE"""
        params = [user.id]
        if personal:
            statement += " AND l.book_id IS NOT NULL"
# Параметризованные условия фильтрации.
        for value, clause in [
            (genre, "g.name=%s"),
            (author, "a.name=%s"),
            (status, "s.name=%s"),
            (start, "l.finished_on>=%s"),
            (end, "l.finished_on<=%s"),
            (book_id, "b.id=%s"),
            (work_key, "b.work_key=%s"),
        ]:
            if value is not None and value != "":
                if isinstance(value, str) and "\x00" in value:
                    raise ValueError("Недопустимый символ в запросе.")
                statement += " AND " + clause
                params.append(value)
        statement += " ORDER BY b.id"
        if session is None:
            with self.connect(user, snapshot=True) as db:
                rows = db.execute(statement, params).fetchall()
        else:
            rows = session.execute(statement, params).fetchall()
        q = query.strip().casefold()
        keys = {"title": ("title",), "author": ("author",), "genre": ("genre",)}.get(
            field, ("title", "author", "genre")
        )
        return [r for r in rows if not q or any(q in (r[k] or "").casefold() for k in keys)]

    @staticmethod
    def _catalogue(db, work, genre):
        key = work["work_key"]
        # Сериализация добавления одного произведения.
        db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (key,))
        known = db.execute("SELECT id FROM books WHERE work_key=%s", (key,)).fetchone()
        if known:
            return known["id"]
        aid = None
        if work.get("author"):
            author_key = work.get("author_key")
            author = db.execute(
                """INSERT INTO authors(author_key,name,birth_date,death_date,bio)
                          VALUES(%s,%s,%s,%s,%s) ON CONFLICT(author_key) DO NOTHING RETURNING id""",
                (author_key, work["author"], work.get("birth_date"), work.get("death_date"), work.get("bio")),
            ).fetchone()
            if not author:
                author = db.execute("SELECT id FROM authors WHERE author_key=%s", (author_key,)).fetchone()
            aid = author["id"]
        return db.execute(
            """INSERT INTO books(work_key,title,author_id,genre_id,year,pages,description,cover_id,
                          external_rating,external_votes)
                          VALUES(%s,%s,%s,(SELECT id FROM genres WHERE name=%s),%s,%s,%s,%s,%s,%s) RETURNING id""",
            (
                key,
                work["title"],
                aid,
                genre,
                work.get("year"),
                work.get("pages"),
                work.get("description"),
                work.get("cover_id"),
                work.get("external_rating"),
                work.get("external_votes"),
            ),
        ).fetchone()["id"]

    def add(self, user, fields, *, book_id=None, work=None, genre=None):
        values = personal_fields(**fields)
        if genre and "\x00" in genre:
            raise ValueError("Проверьте жанр.")
        try:
            with self.connect(user) as db:
                if work is not None:
                    if genre and not db.execute("SELECT name FROM genres WHERE name=%s", (genre,)).fetchone():
                        raise ValueError("Выберите жанр из справочника.")
                    book_id = self._catalogue(db, work, genre or None)
                elif not db.execute("SELECT id FROM books WHERE id=%s", (book_id,)).fetchone():
                    raise Missing("Нет такой книги.")
                db.execute("CALL add_entry(%s,%s,%s,%s,%s,%s)", (user.id, book_id, *values))
            self.journal.write(user, "INSERT", book_id=book_id, new=dict(status=values[0], rating=values[1]))
            return book_id
        except psycopg.IntegrityError:
            raise Conflict("Запись уже существует или данные некорректны.") from None

    def save(self, book_id, *, user, status, rating=None, review="", finished_on=None):
        fields = personal_fields(status, rating, review, finished_on)
        with self.connect(user) as db:
            before = db.execute(
                """SELECT s.name AS status,l.rating FROM library_entries l
                   JOIN reading_statuses s ON s.id=l.status_id
                   WHERE l.user_id=%s AND l.book_id=%s FOR UPDATE OF l""",
                (user.id, book_id),
            ).fetchone()
            updated = db.execute(
                """UPDATE library_entries SET status_id=(SELECT id FROM reading_statuses WHERE name=%s),
                                    rating=%s,review=%s,finished_on=%s
                                    WHERE user_id=%s AND book_id=%s""",
                (*fields, user.id, book_id),
            )
            if not updated.rowcount:
                raise Missing("В вашей библиотеке нет такой записи.")

        self.journal.write(
            user, "UPDATE", book_id=book_id, old=before, new=dict(status=fields[0], rating=fields[1])
        )

    def remove(self, book_id, user):
        with self.connect(user) as db:
            before = db.execute(
                """DELETE FROM library_entries WHERE user_id=%s AND book_id=%s
                   RETURNING (SELECT name FROM reading_statuses WHERE id=library_entries.status_id) AS status,rating""",
                (user.id, book_id),
            ).fetchone()
            if not before:
                raise Missing("В вашей библиотеке нет такой записи.")
        self.journal.write(user, "DELETE", book_id=book_id, old=before)

    def statistics(self, start, end, user):
        left, right = period(start, end)
        params = (user.id, left, right)
        with self.connect(user, snapshot=True) as db:
            metrics = db.execute("SELECT * FROM reading_summary(%s,%s,%s)", params).fetchone()
            groups = db.execute("SELECT * FROM reading_genres(%s,%s,%s)", params).fetchall()
            months = {
                r["label"]: r["total"]
                for r in db.execute(
                    """
                 SELECT to_char(finished_on,'YYYY-MM') label,count(*) total FROM library_entries
                 WHERE user_id=%s AND status_id=3 AND finished_on BETWEEN %s AND %s
                 GROUP BY 1 ORDER BY 1""",
                    params,
                )
            }
            ratings = {
                str(r["rating"]): r["total"]
                for r in db.execute(
                    """
                 SELECT rating,count(*) total FROM library_entries
                 WHERE user_id=%s AND status_id=3 AND finished_on BETWEEN %s AND %s AND rating IS NOT NULL
                 GROUP BY rating""",
                    params,
                )
            }
            rows = self.rows(user, personal=True, status=STATUSES[2], start=left, end=right, session=db)
        genres = {r["label"]: r["total"] for r in groups}
        ranked = [k for k in genres if k != "Без жанра"]
        favorite = ", ".join(k for k in ranked if genres[k] == genres[ranked[0]]) or None
        return dict(
            count=metrics["total"],
            pages=metrics["pages"],
            known=metrics["known"],
            average=float(metrics["average"]) if metrics["average"] is not None else None,
            favorite=favorite,
            genres=genres,
            months=months,
            ratings={str(i): ratings.get(str(i), 0) for i in range(1, 6)},
            rows=sorted(rows, key=lambda r: r["finished_on"], reverse=True),
        )

    def ranking(
        self,
        genre,
        user,
        *,
        author="",
        query="",
        minimum=None,
        votes=None,
        mode="external",
        sort="rank",
        descending=False,
    ):
        if sort not in (
            "rank",
            "title",
            "author",
            "genre",
            "year",
            "external_rating",
            "external_votes",
            "rating",
            "difference",
        ):
            raise ValueError("Неизвестный столбец.")
        personal = mode == "personal"
        metric = "rating" if personal else "external_rating"
        rows = [r for r in self.rows(user, personal=personal) if r[metric] is not None]
        rows.sort(
            key=lambda r: (
                -r[metric],
                0 if personal else -(r["external_votes"] or 0),
                r["title"].casefold(),
                r["id"],
            )
        )
        for i, r in enumerate(rows, 1):
            r["rank"] = i
            r["difference"] = (
                round(r["rating"] - r["external_rating"], 2)
                if r["rating"] and r["external_rating"] is not None
                else None
            )
        rows = [
            r
            for r in rows
            if (not genre or genre == r["genre"])
            and (not author or author == r["author"])
            and query.strip().casefold() in r["title"].casefold()
            and (minimum is None or r[metric] >= minimum)
            and (votes is None or (r["external_votes"] is not None and r["external_votes"] >= votes))
        ]

        def key(r):
            v = r[sort]
            return v.casefold() if isinstance(v, str) else v

        return sorted([r for r in rows if r[sort] is not None], key=key, reverse=descending) + [
            r for r in rows if r[sort] is None
        ]
