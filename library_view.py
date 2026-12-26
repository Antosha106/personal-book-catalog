from nicegui import ui

from book_form import book_title, confirm_remove, detail, edit
from repository import STATUSES
from widgets import button, cover, day, details_line, heading, paginate, select


async def library(page_ui):
    with ui.row().classes("heading"):
        heading("Моя библиотека", "Личные записи, оценки и отзывы")
        button("Добавить книгу", lambda: page_ui.show("catalog"), primary=True)
    with ui.row().classes("toolbar"):
        query = ui.input("Название или автор").props("outlined dense clearable").classes("searchfield")
        genre = select(["Все жанры"], "Жанр", "Все жанры")
        author = select(["Все авторы"], "Автор", "Все авторы")
        order = select(
            ["Сначала новые", "Название", "Автор", "Моя оценка", "Дата завершения"],
            "Порядок",
            "Сначала новые",
        )
        button("Найти", lambda: draw())
    controls = ui.row().classes("heading")
    results = ui.column().classes("w-full gap-0")
    state = {"status": "Все", "rows": [], "page": 0}

    def switch(value):
        if value in ("Список", "Таблица"):
            page_ui.view = value
        else:
            state["status"] = value
        draw()

    def actions(r):
        with ui.row().classes("gap-2 no-wrap"):
            button("Изменить", lambda: edit(page_ui, r, refresh), small=True)
            button("Удалить", lambda: confirm_remove(page_ui, r, refresh), small=True, flat=True).props(
                "color=negative"
            )

    def draw(page=0):
        if results.is_deleted:
            return
        q = (query.value or "").strip().casefold()
        rows = [
            r
            for r in state["rows"]
            if q in (r["title"] + " " + (r["author"] or "")).casefold()
            and (genre.value == "Все жанры" or genre.value == r["genre"])
            and (author.value == "Все авторы" or author.value == r["author"])
        ]
        controls.clear()
        with controls:
            with ui.row().classes("gap-1 filters"):
                for key in ("Все", *STATUSES):
                    n = sum(key == "Все" or r["status"] == key for r in rows)
                    button(
                        f"{key}  ·  {n}",
                        lambda k=key: switch(k),
                        small=True,
                        flat=state["status"] != key,
                        primary=state["status"] == key,
                    )
            with ui.row().classes("gap-0"):
                for key in ("Список", "Таблица"):
                    button(key, lambda k=key: switch(k), small=True, primary=key == page_ui.view)
        if state["status"] != "Все":
            rows = [r for r in rows if r["status"] == state["status"]]
        sort = {
            "Сначала новые": "added_on",
            "Название": "title",
            "Автор": "author",
            "Моя оценка": "rating",
            "Дата завершения": "finished_on",
        }[order.value]
        rows.sort(
            key=lambda r: (
                (r[sort] or "").casefold()
                if sort in ("title", "author")
                else (r[sort] or (0 if sort == "rating" else "")),
                r["id"],
            ),
            reverse=sort not in ("title", "author"),
        )
        results.clear()
        with results:
            if not rows:
                ui.label(
                    "Ничего не найдено." if state["rows"] else "В библиотеке пока нет книг. Начните с поиска."
                ).classes("empty")
                return
            state["page"] = min(page, (len(rows) - 1) // 12)
            subset = paginate(rows, state["page"], draw)
            if page_ui.view == "Таблица":
                with ui.element("div").classes("tablewrap"), ui.element("table").classes("catalog-table"):
                    with ui.element("tr"):
                        for h in (
                            "Книга и автор",
                            "Жанр",
                            "Год",
                            "Статус",
                            "Оценка",
                            "Завершено",
                            "Действия",
                        ):
                            with ui.element("th"):
                                ui.label(h)
                    for r in subset:
                        with ui.element("tr"):
                            with ui.element("td"):
                                book_title(page_ui, r)
                            for value in (
                                r["genre"],
                                r["year"],
                                r["status"],
                                r["rating"],
                                day(r["finished_on"]),
                            ):
                                with ui.element("td"):
                                    ui.label(str(value or "—"))
                            with ui.element("td"):
                                actions(r)
            else:
                for r in subset:
                    with ui.row().classes("bookrow"):
                        with ui.element("button").on("click", lambda item=r: detail(page_ui, item)):
                            cover(r)
                        with ui.column().classes("bookbody gap-1"):
                            book_title(page_ui, r)
                            ui.label(details_line(r)).classes("muted")
                            if r["review"]:
                                ui.label(r["review"][:180] + ("…" if len(r["review"]) > 180 else "")).classes(
                                    "excerpt"
                                )
                        with ui.column().classes("bookstatus gap-1"):
                            ui.label(r["status"]).classes("book-name")
                            ui.label(f"Оценка {r['rating']} из 5" if r["rating"] else "Без оценки").classes(
                                "muted"
                            )
                            if r["finished_on"]:
                                ui.label(day(r["finished_on"])).classes("muted")
                        actions(r)

    async def refresh():
        data = await page_ui.request("GET", "/library")
        if data is None or results.is_deleted:
            return
        state["rows"] = data
        for control, key, all_label in [(genre, "genre", "Все жанры"), (author, "author", "Все авторы")]:
            values = [all_label, *sorted({r[key] for r in data if r[key]})]
            control.set_options(values, value=control.value if control.value in values else all_label)
        draw(state["page"])

    for control in (genre, author, order, query):
        control.on_value_change(lambda: draw())
    await refresh()
