from nicegui import ui

from book_form import detail
from widgets import (
    button,
    heading,
    number,
    paginate,
    select,
    textbutton,
)


async def rating(page_ui):
    heading(
        "Рейтинг книг",
        "Сравнивайте свои оценки с оценками читателей Open Library.",
    )
    mode = ui.toggle({"personal": "Мой рейтинг", "external": "Open Library"}, value="personal").props(
        "no-caps unelevated"
    )
    state = {"sort": "rank", "descending": False, "seq": 0}
    with ui.row().classes("toolbar"):
        query = ui.input("Название").props("outlined dense clearable").classes("field")
        genre = select(["Все жанры"], "Жанр", "Все жанры")
        author = select(["Все авторы"], "Автор", "Все авторы")
        minimum = ui.number("Оценка от", min=1, max=5, step=0.1).props("outlined dense").classes("numeric")
        votes = ui.number("Голосов от", min=0, step=1).props("outlined dense").classes("numeric")
        button("Найти", lambda: refresh(), primary=True)
        button("Сбросить", lambda: reset())
    note = ui.label("").classes("muted")
    results = ui.column().classes("w-full gap-2")

    async def reset():
        state.update(sort="rank", descending=False)
        query.set_value("")
        minimum.set_value(None)
        votes.set_value(None)
        genre.set_value("Все жанры")
        author.set_value("Все авторы")
        await refresh()

    async def sort_by(key):
        state.update(
            sort=key,
            descending=not state["descending"]
            if key == state["sort"]
            else key in ("external_rating", "external_votes", "rating", "year", "difference"),
        )
        await refresh()

    async def refresh():
        if results.is_deleted:
            return
        state["seq"] += 1
        seq = state["seq"]
        params = dict(
            mode=mode.value,
            sort=state["sort"],
            descending=state["descending"],
            q=query.value or "",
        )
        if genre.value != "Все жанры":
            params["genre"] = genre.value
        if author.value != "Все авторы":
            params["author"] = author.value
        if minimum.value is not None:
            params["minimum"] = minimum.value
        if mode.value == "external" and votes.value is not None:
            if not float(votes.value).is_integer():
                note.set_text("Количество голосов должно быть целым.")
                return
            params["votes"] = int(votes.value)
        rows = await page_ui.request("GET", "/rating", params=params, error=note)
        if rows is None or results.is_deleted or seq != state["seq"]:
            return
        note.set_text(
            "По вашей оценке, при равенстве — по названию. Прочерк означает отсутствие данных Open Library."
            if mode.value == "personal"
            else "По средней оценке Open Library, при равенстве — по числу голосов. Разница — ваша оценка минус средняя."
        )
        headers = [
            ("rank", "Место"),
            ("title", "Название"),
            ("author", "Автор"),
            ("genre", "Жанр"),
            ("year", "Год"),
            ("external_rating", "Оценка Open Library"),
            ("external_votes", "Голоса"),
            ("rating", "Моя"),
            ("difference", "Разница"),
        ]

        def draw(page=0):
            results.clear()
            with results:
                if not rows:
                    filtered = bool(
                        params.get("q") or any(k in params for k in ("minimum", "genre", "author", "votes"))
                    )
                    ui.label(
                        "Нет книг по заданным условиям."
                        if filtered
                        else "Поставьте книге оценку в разделе «Моя библиотека»."
                        if mode.value == "personal"
                        else "У сохранённых книг нет оценок Open Library. Для повторной проверки запустите refresh_ratings.bat."
                    ).classes("empty")
                    return
                subset = paginate(rows, page, draw)
                with (
                    ui.element("div").classes("tablewrap"),
                    ui.element("table").classes("catalog-table ranks"),
                ):
                    with ui.element("tr"):
                        for key, title in headers:
                            flag = (" ↓" if state["descending"] else " ↑") if key == state["sort"] else ""
                            with ui.element("th"):
                                textbutton(title + flag, lambda k=key: sort_by(k))
                    for r in subset:
                        with (
                            ui.element("tr")
                            .classes("clickrow")
                            .on("click", lambda item=r: detail(page_ui, item))
                        ):
                            for key, _ in headers:
                                value = r[key]
                                if key == "external_rating":
                                    value = number(value, 2)
                                if key == "difference" and value is not None:
                                    value = f"{value:+.2f}".replace(".", ",")
                                with ui.element("td"):
                                    ui.label(str(value) if value is not None else "—").classes(
                                        "book-name" if key == "title" else ""
                                    )

        draw()

    async def options():
        current = mode.value
        votes.set_visibility(current == "external")
        results.clear()
        data = await page_ui.request("GET", "/rating", params={"mode": current})
        if mode.value != current:
            return
        if data is None or results.is_deleted:
            return
        for control, key, default in [(genre, "genre", "Все жанры"), (author, "author", "Все авторы")]:
            control.set_options([default, *sorted({r[key] for r in data if r[key]})], value=default)
        await reset()

    query.on("keydown.enter", refresh)
    for ctrl in (author, genre):
        ctrl.on_value_change(refresh)
    mode.on_value_change(options)
    await options()
