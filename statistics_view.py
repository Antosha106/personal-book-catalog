from datetime import date, timedelta

from nicegui import ui

from book_form import detail
from widgets import (
    Calendar,
    button,
    day,
    heading,
    number,
    textbutton,
)


async def stats(page_ui):
    heading("Статистика чтения", "Учитываются книги со статусом «Прочитано» по дате завершения включительно.")
    with ui.row().classes("toolbar"):
        start, end = Calendar("Начало"), Calendar("Конец")
        start.bounds = lambda: (None, end.value)
        end.bounds = lambda: (start.value, None)
        today = date.today()

        async def quick(left):
            start.set(left.isoformat() if left else None)
            end.set(today.isoformat() if left else None)
            await refresh()

        for title, left in [
            ("Месяц", today.replace(day=1)),
            ("Год", today.replace(day=1, month=1)),
            ("30 дней", today - timedelta(days=29)),
            ("Всё время", None),
        ]:
            button(title, lambda d=left: quick(d), small=True)
    results = ui.column().classes("w-full gap-4")
    seq = 0

    async def refresh():
        nonlocal seq
        seq += 1
        now = seq
        params = {name: v for name, v in [("start", start.value), ("end", end.value)] if v}
        s = await page_ui.request("GET", "/statistics", params=params)
        if s is None or results.is_deleted or now != seq:
            return
        results.clear()
        with results:
            with ui.row().classes("metric-row"):
                for title, value in [
                    ("Прочитано книг", str(s["count"])),
                    ("Страниц в книгах", number(s["pages"])),
                    ("Моя средняя оценка", number(s["average"], 2)),
                    ("Частый жанр", s["favorite"] or "—"),
                ]:
                    with ui.column().classes("metric gap-1"):
                        ui.label(title).classes("muted")
                        ui.label(value).classes("metric-value")
                        if title == "Страниц в книгах":
                            ui.label(f"Объём известен у {s['known']} из {s['count']}").classes("muted")
            if not s["count"]:
                ui.label("За этот период нет завершённых книг.").classes("empty")
                return
            ui.label("Нажмите на полосу, чтобы увидеть книги. Повторное нажатие скроет список.").classes(
                "muted"
            )
            with ui.element("div").classes("graphs"):
                chart(page_ui, "По месяцам", s["months"], s["rows"], lambda r: r["finished_on"][:7])
                chart(page_ui, "По жанрам", s["genres"], s["rows"], lambda r: r["genre"] or "Без жанра")
                chart(page_ui, "Мои оценки", s["ratings"], s["rows"], lambda r: str(r["rating"]))
            with ui.expansion("Все прочитанные книги за период").classes("w-full"):
                drill(page_ui, s["rows"])

    start.changed = end.changed = refresh
    await refresh()


def drill(page_ui, rows):
    for r in rows:
        with ui.column().classes("drill gap-1"):
            textbutton(r["title"], lambda item=r: detail(page_ui, item), "book-name")
            ui.label(
                f"{r['author'] or 'Автор не указан'}   ·   {day(r['finished_on'])}   ·   {number(r['rating'])} из 5"
            ).classes("muted")


def chart(page_ui, title, counts, rows, group):
    current = None
    bars = {}

    def toggle(key):
        nonlocal current
        current = None if key == current else key
        for name, bar in bars.items():
            bar.classes(
                add="selected" if name == current else "", remove="" if name == current else "selected"
            )
        detail.clear()
        if current is not None:
            with detail:
                drill(page_ui, [r for r in rows if group(r) == current])

    with ui.column().classes("graph gap-2"):
        ui.label(title).classes("section-title")
        if title == "По месяцам":
            ui.label("Месяцы с завершёнными книгами").classes("muted")
        elif title == "Мои оценки":
            ui.label("Только оценённые книги").classes("muted")
        else:
            ui.label("Включая книги без жанра").classes("muted")
        with ui.column().classes("w-full gap-0 bars"):
            maximum = max(counts.values()) or 1
            for name, count in counts.items():
                with ui.element("button").classes("bar") as bar:
                    bars[name] = bar
                    bar.on("click", lambda k=name: toggle(k))
                    if not count:
                        bar.props("disabled")
                    ui.label(name).classes("axis")
                    with ui.element("div").classes("bar-track"):
                        ui.element("div").classes("bar-fill").style(f"width:{count / maximum * 100:.3f}%")
                    ui.label(str(count)).classes("count")
        detail = ui.column().classes("w-full gap-0")
