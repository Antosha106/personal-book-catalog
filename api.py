"""Прикладной FastAPI. Внешние клиенты и NiceGUI используют одни маршруты."""

from datetime import date
from typing import Literal

import psycopg
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import Depends, FastAPI, HTTPException, Query, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictInt, model_validator

from openlibrary import MISSING, Offline, OpenLibrary, image_type
from repository import STATUSES, Conflict, Expired, Missing


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Credentials(Input):
    name: str = Field(min_length=2, max_length=48)
    password: SecretStr = Field(min_length=8, max_length=128)


class Entry(Input):
    status: Literal["Хочу прочитать", "Читаю", "Прочитано"]
    rating: StrictInt | None = Field(default=None, ge=1, le=5)
    review: str = Field(default="", max_length=5000)
    finished_on: date | None = None

    @model_validator(mode="after")
    def dates(self):
        if (self.status == STATUSES[2]) != (self.finished_on is not None):
            raise ValueError("Проверьте статус и дату.")
        return self


class Addition(Input):
    entry: Entry
    book_id: StrictInt | None = Field(default=None, gt=0)
    work_key: str | None = Field(default=None, pattern=r"^OL[0-9]{1,14}W$")
    author_index: StrictInt = Field(default=0, ge=0)
    genre: str | None = Field(default=None, max_length=100)


def create_api(repo, remote=None):
    api = FastAPI(title="Личный каталог книг", version="0.5.1", redoc_url=None)
    remote = remote or OpenLibrary()
    hasher = PasswordHasher()
    bearer = HTTPBearer(auto_error=False)

    async def invalid(request, exc):
        return JSONResponse({"detail": "Проверьте поля формы, допустимые значения и даты."}, 422)

    async def unavailable(request, exc):
        return JSONResponse({"detail": "База данных недоступна. Проверьте подключение и схему."}, 503)

    async def rejected(request, exc):
        status = (
            409
            if isinstance(exc, Conflict)
            else 404
            if isinstance(exc, Missing)
            else 503
            if isinstance(exc, Offline)
            else 422
        )
        return JSONResponse({"detail": str(exc)}, status)

    @api.exception_handler(Expired)
    async def expired(request, exc):
        return JSONResponse({"detail": "Сеанс завершён. Войдите снова."}, 401)

    api.add_exception_handler(RequestValidationError, invalid)
    api.add_exception_handler(psycopg.Error, unavailable)
    for cls in (ValueError, Offline):
        api.add_exception_handler(cls, rejected)

    def uid(auth=Depends(bearer)):
        if not auth:
            raise HTTPException(401, "Войдите в учётную запись.")
        return repo.authenticate(auth.credentials)

    @api.post("/register", summary="Зарегистрироваться", status_code=201)
    def register(data: Credentials):
        name = data.name.strip()
        password = data.password.get_secret_value()
        if len(name) < 2 or not name.isprintable() or not password.strip() or "\x00" in password:
            raise ValueError("Укажите имя и пароль.")
        return repo.register(name, hasher.hash(password))

    @api.post("/login", summary="Войти")
    def login(data: Credentials):
        if not data.name.isprintable():
            raise HTTPException(401, "Неверное имя или пароль.")
        account = repo.account(data.name.strip())
        if account and account["password_hash"]:
            try:
                hasher.verify(account["password_hash"], data.password.get_secret_value())
                return repo.login(account)
            except VerificationError:
                pass
        raise HTTPException(401, "Неверное имя или пароль.")

    @api.post("/pulse", summary="Подтвердить соединение с вкладкой")
    def pulse(user=Depends(uid)):
        return {"ok": True}

    @api.post("/logout", summary="Завершить сеанс")
    def logout(auth=Depends(bearer)):
        if auth:
            repo.logout(auth.credentials)
        return {"ok": True}

    @api.get("/references", summary="Жанры и статусы")
    def references(user=Depends(uid)):
        return repo.references(user)

    @api.get("/catalog", summary="Поиск по сохранённому каталогу")
    def catalogue(q: str = "", field: Literal["all", "author", "title", "genre"] = "all", user=Depends(uid)):
        return repo.rows(user=user, query=q, field=field)

    @api.get("/search", summary="Поиск в Open Library")
    def search(
        q: str = Query(min_length=1, max_length=180),
        field: Literal["q", "author", "title"] = "q",
        page: int = Query(default=1, ge=1, le=100),
        limit: int = Query(default=12, ge=1, le=60),
        user=Depends(uid),
    ):
        if not q.strip():
            raise ValueError("Введите запрос.")
        records, more = remote.search(q.strip(), field, page, limit)
        stored = {r["work_key"]: r for r in repo.rows(user=user) if r["work_key"]}
        rows = []
        for item in records:
            saved = stored.get(item["work_key"])
            if saved and item["external_rating"] is not None:
                saved.update(external_rating=item["external_rating"], external_votes=item["external_votes"])
            rows.append(saved or item)
        return {"rows": rows, "more": more}

    @api.get("/works/{key}", summary="Сведения о найденном произведении и авторе")
    def details(key: str, author_index: int = Query(default=0, ge=0), user=Depends(uid)):
        local = repo.rows(user=user, work_key=key)
        return local[0] if local else remote.details(key, author_index)

    @api.get("/covers/{cover_id}", summary="Обложка или нейтральная заглушка")
    def covers(cover_id: int, work_key: str | None = Query(default=None, pattern=r"^OL[0-9]{1,14}W$")):
        data = remote.image(cover_id, work_key)
        if data:
            return Response(
                data, media_type=image_type(data), headers={"Cache-Control": "public, max-age=86400"}
            )
        return Response(MISSING, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})

    @api.get("/library", summary="Личная библиотека")
    def library(q: str = "", genre: str = "", author: str = "", status: str = "", user=Depends(uid)):
        return repo.rows(user=user, personal=True, query=q, genre=genre, author=author, status=status)

    @api.post("/library", status_code=201, summary="Добавить произведение")
    def add(data: Addition, user=Depends(uid)):
        if bool(data.book_id) == bool(data.work_key):
            raise ValueError("Укажите один идентификатор книги.")
        book_id, work = data.book_id, None
        if data.work_key:
            match = repo.rows(user=user, work_key=data.work_key)
            if match:
                book_id = match[0]["id"]
            else:
                work = remote.details(data.work_key, data.author_index)
        new_id = repo.add(user, data.entry.model_dump(), book_id=book_id, work=work, genre=data.genre)
        return {"id": new_id}

    @api.put("/library/{book_id}", summary="Изменить собственную запись")
    def edit(book_id: int, data: Entry, user=Depends(uid)):
        repo.save(book_id, user=user, **data.model_dump())
        return {"ok": True}

    @api.delete("/library/{book_id}", summary="Удалить собственную запись")
    def remove(book_id: int, user=Depends(uid)):
        repo.remove(book_id, user)
        return {"ok": True}

    @api.get("/statistics", summary="Сводка и состав показателей за период")
    def statistics(start: date | None = None, end: date | None = None, user=Depends(uid)):
        return repo.statistics(start, end, user)

    @api.get("/rating", summary="Рейтинг справочного каталога")
    def ranking(
        mode: Literal["personal", "external"] = "external",
        genre: str = "",
        author: str = "",
        q: str = "",
        minimum: float | None = Query(default=None, ge=1, le=5),
        votes: int | None = Query(default=None, ge=0),
        sort: str = "rank",
        descending: bool = False,
        user=Depends(uid),
    ):
        return repo.ranking(
            genre,
            user,
            mode=mode,
            author=author,
            query=q,
            minimum=minimum,
            votes=votes,
            sort=sort,
            descending=descending,
        )

    return api
