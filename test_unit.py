"""Проверки без подключения к рабочей базе и без сети."""

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from secrets import token_urlsafe
from unittest.mock import patch

import httpx

from api import Credentials
from openlibrary import Offline, OpenLibrary, cover, normalize
from repository import STATUSES, period, personal_fields


def fixture(path, **params):
    if path == "search.json":
        return {
            "numFound": 2,
            "docs": [
                {
                    "key": "/works/OL10W",
                    "title": "Первая",
                    "author_name": ["Автор А", "Автор Б"],
                    "author_key": ["OL1A", "OL2A"],
                    "ratings_average": 4.25,
                    "ratings_count": 27,
                    "subject": ["fiction"],
                    "number_of_pages_median": 50,
                },
                {"key": "/works/OL11W", "title": "Вторая"},
            ],
        }
    if path == "works/OL10W.json":
        return {"description": {"value": "Описание"}}
    if path == "authors/OL2A.json":
        return {"bio": "Биография"}
    raise Offline("Нет данных")


class TestUnit(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.remote = OpenLibrary()

    def test_password_hidden(self):
        password = token_urlsafe(19)
        self.assertNotIn(password, repr(Credentials(name="Reader", password=password)))

    def test_dates(self):
        for start, end in [
            (date(1, 1, 1), None),
            (None, date.today() + timedelta(days=1)),
            (date(2019, 1, 1), date(2018, 1, 1)),
        ]:
            self.assertRaises(ValueError, period, start, end)
        self.assertEqual(period(None, None), (date(1900, 1, 1), date.today()))

    def test_entry(self):
        self.assertRaises(ValueError, personal_fields, STATUSES[2])
        self.assertRaises(ValueError, personal_fields, STATUSES[1], 0)
        self.assertRaises(ValueError, personal_fields, STATUSES[1], review="x" * 5001)
        self.assertEqual(personal_fields(STATUSES[1], 4, " Текст "), ("Читаю", 4, "Текст", None))

    def test_bad_metadata(self):
        self.assertIsNone(normalize({"key": "bad", "title": "Test"}))
        row = normalize(
            {"key": "OL1W", "title": "Test", "ratings_count": 0, "ratings_average": 5, "cover_i": -1}
        )
        self.assertIsNone(row["external_rating"])
        self.assertIsNone(row["cover_id"])

    def test_cover_cache(self):
        data = b"\xff\xd8example"
        with patch("openlibrary.httpx.get", return_value=httpx.Response(200, content=data)) as get:
            for _ in range(2):
                self.assertEqual(cover(5, Path(self.temp.name)), data)
            self.assertEqual(get.call_count, 1)

    def test_missing_cover_uses_matching_edition(self):
        folder = Path(self.temp.name)
        jpeg = b"\xff\xd8example"

        def metadata(path):
            if "/editions." in path:
                return {
                    "entries": [
                        {"works": [{"key": "/works/OL999W"}], "covers": [99]},
                        {"works": [{"key": "/works/OL10W"}], "covers": [-1, 25]},
                    ]
                }
            return {"covers": [-1, None]}

        with (
            patch.object(self.remote, "extra", side_effect=metadata) as fetch,
            patch("openlibrary.httpx.get", return_value=httpx.Response(200, content=jpeg)) as get,
        ):
            self.assertEqual(self.remote.image(0, "OL10W", folder), jpeg)
            self.assertIn("/25-M.jpg", get.call_args.args[0])
            self.assertEqual(self.remote.image(0, "OL10W", folder), jpeg)
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(get.call_count, 1)

    def test_alternate_work_cover_and_corrupt_file(self):
        folder = Path(self.temp.name)
        (folder / "17.jpg").write_bytes(b"broken")
        png = b"\x89PNG\r\n\x1a\nexample"
        with (
            patch.object(self.remote, "extra", return_value={"covers": [-1, 17, 18]}),
            patch(
                "openlibrary.httpx.get",
                side_effect=[httpx.Response(404), httpx.Response(404), httpx.Response(200, content=png)],
            ) as get,
        ):
            self.assertEqual(self.remote.image(17, "OL10W", folder), png)
            self.assertIn("/18-M.jpg", get.call_args.args[0])

    def test_smaller_cover_after_network_failure(self):
        folder = Path(self.temp.name)
        jpeg = b"\xff\xd8example"
        with patch(
            "openlibrary.httpx.get",
            side_effect=[httpx.ReadTimeout("timeout"), httpx.Response(200, content=jpeg)],
        ) as get:
            self.assertEqual(cover(5, folder), jpeg)
            self.assertIn("/5-S.jpg", get.call_args.args[0])

    def test_no_cover_in_either_source(self):
        with patch.object(self.remote, "extra", return_value={}), patch("openlibrary.httpx.get") as get:
            self.assertIsNone(self.remote.image(0, "OL10W", Path(self.temp.name)))
            get.assert_not_called()

    def test_search_order(self):
        from widgets import ordered_books

        rows = [
            dict(author="Ян", title="А", external_votes=1),
            dict(author=None, title="В", external_votes=None),
            dict(author="Анна", title="Б", external_votes=15),
        ]
        for order, expected in [
            ("author", [2, 0, 1]),
            ("author_desc", [0, 2, 1]),
            ("title", [0, 2, 1]),
            ("title_desc", [1, 2, 0]),
            ("popular", [2, 0, 1]),
            ("default", [0, 1, 2]),
        ]:
            self.assertEqual(ordered_books(rows, order), [rows[i] for i in expected])

    def test_score_fallback(self):
        def fetch(path, **params):
            if path == "works/OL11W/ratings.json":
                return {"summary": {"average": 3.5, "count": 20}}
            return fixture(path, **params)

        self.remote.fetch = fetch
        self.remote.search("test", "q")
        book = self.remote.details("OL11W")
        self.assertEqual((book["external_rating"], book["external_votes"]), (3.5, 20))

    def test_score_absent(self):
        self.remote.fetch = lambda path: {"summary": {"average": 0, "count": 0}}
        self.assertIsNone(self.remote.score("OL11W"))
        self.remote.fetch = lambda path: {"summary": {"average": 6, "count": 5}}
        self.assertRaises(Offline, self.remote.score, "OL11W")
