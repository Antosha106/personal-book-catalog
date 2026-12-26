from nicegui import ui

from book_form import book_title, detail, edit
from widgets import (
    button,
    cover,
    details_line,
    external_label,
    heading,
    ordered_books,
    select,
)


async def catalog(page_ui):
    heading("Поиск книг", "Ищите произведения в Open Library или среди уже сохранённых книг.")
    with ui.row().classes("toolbar"):
        query = (
            ui.input("Поисковый запрос")
            .props("outlined dense maxlength=180 clearable")
            .classes("searchfield")
        )
        field = select(
            {"q": "Везде", "title": "Название", "author": "Автор", "genre": "Жанр"}, "Искать по", "q"
        )
        source = select(["Open Library", "Местный каталог"], "Источник", "Open Library")
        button("Найти", lambda: search(), primary=True)
    with ui.row().classes("items-center gap-3"):
        order = select(
            {
                "default": "Исходный порядок",
                "author": "Автор А–Я",
                "author_desc": "Автор Я–А",
                "title": "Название А–Я",
                "title_desc": "Название Я–А",
                "popular": "По популярности",
            },
            "Сортировка",
            "default",
            "w-56",
        )
        status = ui.label("").classes("muted")
    results = ui.column().classes("w-full gap-3")
    state = {"seq": 0, "rows": [], "more": False, "remote": False, "batch": 0, "q": "", "busy": False}

    def field_change():
        if field.value == "genre":
            source.set_value("Местный каталог")
            source.disable()
        else:
            source.enable()

    field.on_value_change(field_change)

    async def updated():
        seq = state["seq"]
        saved = await page_ui.request("GET", "/catalog")
        if saved is not None and not results.is_deleted and seq == state["seq"]:
            by_key = {r["work_key"]: r for r in saved}
            for i, item in enumerate(state["rows"]):
                if item["work_key"] in by_key:
                    state["rows"][i] = by_key[item["work_key"]]
            render(state.get("page", 0))

    def render(page=0):
        if results.is_deleted or state["busy"]:
            return
        state["page"] = page
        rows = ordered_books(state["rows"], order.value)
        results.clear()
        origin = "Open Library" if state["remote"] else "Местный каталог"
        if not rows:
            status.set_text("Ничего не найдено." if state["q"] else "В местном каталоге пока нет книг.")
            return
        label = f"{origin} · загружено {len(rows)} · страница {page + 1}"
        if order.value == "popular":
            label += " · сначала больше голосов Open Library"
        status.set_text(label)
        with results:
            if state["more"]:
                with ui.row().classes("items-center"):
                    button("Загрузить ещё", lambda: search(append=True), small=True)
                    ui.label("Сортировка применяется ко всем загруженным книгам.").classes("muted")
            with ui.element("div").classes("shelf"):
                for r in rows[page * 12 : (page + 1) * 12]:
                    with ui.column().classes("shelf-book gap-1"):
                        with ui.element("button").on("click", lambda item=r: detail(page_ui, item)):
                            cover(r)
                        book_title(page_ui, r)
                        ui.label(details_line(r)).classes("muted")
                        ui.label(external_label(r)).classes("muted")
                        if r.get("status"):
                            ui.label("В библиотеке").classes("owned")
                        else:
                            button(
                                "Добавить", lambda item=r: edit(page_ui, item, updated, new=True), small=True
                            ).classes("mt-auto")
            with ui.row().classes("gap-2"):
                if page:
                    button("Назад", lambda: render(page - 1))
                if (page + 1) * 12 < len(rows):
                    button("Далее", lambda: render(page + 1))
                elif state["more"]:
                    button("Загрузить ещё книги", lambda: search(append=True), small=True)

    async def search(*, local_start=False, append=False):
        if results.is_deleted or (append and state["busy"]):
            return
        state["seq"] += 1
        seq = state["seq"]
        if not append:
            state.update(
                remote=not local_start and source.value == "Open Library",
                q=(query.value or "").strip(),
                criterion=field.value,
                rows=[],
                more=False,
                batch=0,
                page=0,
                busy=False,
            )
            results.clear()
        remote, q, criterion = state["remote"], state["q"], state["criterion"]
        if remote and not q:
            status.set_text("Введите название или имя автора для поиска в Open Library.")
            return
        state["busy"] = True
        status.set_text("Запрашиваем Open Library…" if remote else "Ищем в каталоге…")
        if remote:
            data = await page_ui.request(
                "GET",
                "/search",
                params=dict(q=q, field=criterion, page=state["batch"] + 1, limit=60),
                error=status,
            )
        else:
            data = await page_ui.request(
                "GET",
                "/catalog",
                params=dict(q=q, field="all" if criterion == "q" else criterion),
                error=status,
            )
        if results.is_deleted or seq != state["seq"]:
            return
        state["busy"] = False
        if data is None:
            return
        old = len(state["rows"])
        if remote:
            state["batch"] += 1
            state["more"] = data["more"] and state["batch"] < 20
            by_key = {r["work_key"]: r for r in state["rows"] + data["rows"]}
            state["rows"] = list(by_key.values())
        else:
            state["rows"] = data
        render(old // 12 if append and order.value == "default" and len(state["rows"]) > old else 0)

    query.on("keydown.enter", lambda: search())
    order.on_value_change(lambda: render())
    await search(local_start=True)
