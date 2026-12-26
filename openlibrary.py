"""Доступ к Open Library. Только сервер получает справочные поля."""

import re
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock, Semaphore
from time import monotonic, sleep

import httpx

FIELDS = "key,title,author_key,author_name,first_publish_year,number_of_pages_median,cover_i,subject,ratings_average,ratings_count"
CACHE = Path(__file__).with_name(".covers")
WORK = re.compile(r"OL[0-9]{1,14}W")
AUTHOR = re.compile(r"OL[0-9]{1,14}A")
HEADERS = {"User-Agent": "PersonalBookCatalog/0.5.0 (student reading diary)"}
MISSING = """<svg xmlns="http://www.w3.org/2000/svg" width="160" height="226">
<rect width="100%" height="100%" fill="#e1e4da"/>
<text x="80" y="118" font-size="15" font-family="Arial,sans-serif" fill="#596554" text-anchor="middle">Нет обложки</text></svg>"""


class Offline(Exception):
    pass


def string(value):
    if isinstance(value, dict):
        value = value.get("value")
    return value.replace("\x00", "").strip()[:12000] or None if isinstance(value, str) else None


def positive(value):
    return value if type(value) is int and 0 < value <= 2147483647 else None


def normalize(data):
    if not isinstance(data, dict):
        return None
    key = str(data.get("key")).split("/")[-1]
    title = string(data.get("title"))
    if not WORK.fullmatch(key) or not title:
        return None
    names, ids = data.get("author_name") or [], data.get("author_key") or []
    authors = []
    for i, name in enumerate(names if isinstance(names, list) else []):
        aid = ids[i] if isinstance(ids, list) and i < len(ids) else None
        if string(name):
            authors.append(dict(name=string(name), key=aid if AUTHOR.fullmatch(str(aid)) else None))
    subjects = data.get("subject") or []
    rating, votes = data.get("ratings_average"), positive(data.get("ratings_count"))
    if not votes or type(rating) not in (int, float) or not 1 <= rating <= 5:
        rating = None
    return dict(
        work_key=key,
        title=title,
        authors=authors,
        author=authors[0]["name"] if authors else None,
        year=positive(data.get("first_publish_year")),
        pages=positive(data.get("number_of_pages_median")),
        cover_id=positive(data.get("cover_i")),
        external_rating=rating,
        external_votes=votes,
        subjects=[x[:100] for x in subjects[:12] if isinstance(x, str)] if isinstance(subjects, list) else [],
        genre=None,
        status=None,
        rating=None,
        review="",
        finished_on=None,
    )


class OpenLibrary:
    def __init__(self):
        self.lock = Lock()
        self.throttle = Lock()
        self.image_lookups = Semaphore(2)
        self.previous = 0
        self.found = {}

    def fetch(self, path, **params):
        with self.throttle:
            sleep(max(0, self.previous + 1.05 - monotonic()))
            self.previous = monotonic()
        try:
            res = httpx.get(
                "https://openlibrary.org/" + path,
                params=params or None,
                headers=HEADERS,
                timeout=9,
                follow_redirects=True,
            )
            res.raise_for_status()
            data = res.json()
            if isinstance(data, dict):
                return data
        except (httpx.HTTPError, ValueError):
            pass
        raise Offline("Open Library не отвечает. Проверьте подключение или воспользуйтесь местным каталогом.")

    def score(self, key):
        if not WORK.fullmatch(key):
            raise ValueError("Неверный код произведения")
        data = self.fetch(f"works/{key}/ratings.json").get("summary")
        if not isinstance(data, dict):
            raise Offline("Не удалось прочитать оценки.")
        count = data.get("count")
        avg = data.get("average")
        if count == 0:
            return None
        if positive(count) and type(avg) in (float, int) and 1 <= avg <= 5:
            return avg, count
        raise Offline("Неполные сведения о рейтинге.")

    def search(self, query, field, page=1, limit=12):
        params = {field: query, "fields": FIELDS, "limit": limit}
        if page > 1:
            params["page"] = page
        data = self.fetch("search.json", **params)
        docs = data.get("docs")
        if not isinstance(docs, list):
            raise Offline("Не удалось прочитать ответ Open Library.")
        records = [book for d in docs if (book := normalize(d))]
        with self.lock:
            for book in records:
                key = book["work_key"]
                self.found[key] = (monotonic(), book)
            if len(self.found) > 1800:
                self.found = dict(sorted(self.found.items(), key=lambda x: x[1][0])[-1500:])
        return records, (data.get("numFound") or data.get("num_found") or 0) > limit * page

    @lru_cache(maxsize=128)
    def extra(self, path):
        return self.fetch(path)

    def details(self, key, index=0, with_author=True):
        with self.lock:
            stamp, book = self.found.get(key, (0, None))
        if not book or monotonic() - stamp > 1800:
            raise ValueError("Повторите поиск произведения.")
        book = book.copy()
        if book["external_rating"] is None:
            try:
                score = self.score(key)
                if score:
                    book["external_rating"], book["external_votes"] = score
            except Offline:
                pass
        people = book["authors"]
        if not 0 <= index < max(1, len(people)):
            raise ValueError("Выберите автора из списка.")
        if people:
            book.update(author=people[index]["name"], author_key=people[index]["key"])
        try:
            work = self.extra(f"works/{key}.json")
            book["description"] = string(work.get("description"))
            if not book["cover_id"]:
                book["cover_id"] = next(iter(cover_ids(work)), None)
        except Offline:
            pass
        if with_author and book.get("author_key"):
            try:
                info = self.extra(f"authors/{book['author_key']}.json")
                book.update({k: string(info.get(k)) for k in ("bio", "birth_date", "death_date")})
            except Offline:
                pass
        return book

    def image(self, cover_id, work_key=None, folder=CACHE):
        """Поиск обложки книги."""
        if not work_key or not WORK.fullmatch(work_key):
            return cover(cover_id, folder)
        marker = folder / f"{work_key}.txt"
        try:
            last = int(marker.read_text(encoding="ascii"))
            if positive(last):
                cached = cached_image(folder / f"{last}.jpg")
                if cached:
                    return cached
        except (OSError, ValueError):
            pass
        data = cover(cover_id, folder)
        if data:
            return data
        # Длинная полка не должна занять очередь запросов к каталогу.
        with self.image_lookups:
            return self.alternate_image(cover_id, work_key, folder, marker)

    def alternate_image(self, cover_id, work_key, folder, marker):
        tried = {cover_id}
        for path in (f"works/{work_key}.json", f"works/{work_key}/editions.json?limit=12"):
            try:
                info = self.extra(path)
            except Offline:
                break
            records = info.get("entries", []) if "/editions." in path else [info]
            if not isinstance(records, list):
                continue
            for record in records:
                if not isinstance(record, dict):
                    continue
                works = record.get("works")
                if works and (
                    not isinstance(works, list)
                    or not any(isinstance(w, dict) and w.get("key") == "/works/" + work_key for w in works)
                ):
                    continue
                for candidate in cover_ids(record):
                    if candidate in tried:
                        continue
                    tried.add(candidate)
                    data = cover(candidate, folder)
                    if data:
                        write_cache(marker, str(candidate).encode("ascii"))
                        return data
                    if len(tried) >= 4:
                        return None
        return None


def cover_ids(record):
    ids = record.get("covers")
    if isinstance(ids, list):
        yield from (i for i in ids if positive(i))


def image_type(data):
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def cached_image(file):
    try:
        data = file.read_bytes()
        if image_type(data):
            return data
    except OSError:
        pass
    return None


def write_cache(file, data):
    try:
        file.parent.mkdir(exist_ok=True)
        with NamedTemporaryFile(dir=file.parent, delete=False) as tmp:
            tmp.write(data)
        Path(tmp.name).replace(file)
    except OSError:
        # показать изображение если кэш недоступен
        pass


# Отдельные лимиты для картинок и для запросов к каталогу.
downloads = Semaphore(4)


def cover(cover_id, folder=CACHE):
    if not positive(cover_id):
        return None
    file = folder / f"{cover_id}.jpg"
    cached = cached_image(file)
    if cached:
        return cached
    with downloads:
        for size in ("M", "S"):
            try:
                res = httpx.get(
                    f"https://covers.openlibrary.org/b/id/{cover_id}-{size}.jpg?default=false",
                    headers=HEADERS,
                    timeout=7,
                    follow_redirects=True,
                )
            except httpx.HTTPError:
                continue
            if res.status_code in (403, 429):
                break
            if res.status_code == 200 and image_type(res.content) and len(res.content) <= 4_000_000:
                write_cache(file, res.content)
                return res.content
    return None
