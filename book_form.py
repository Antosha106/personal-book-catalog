from datetime import date

from nicegui import ui

from repository import STATUSES
from widgets import (
    Calendar,
    button,
    cover,
    day,
    details_line,
    dialog_box,
    external_label,
    select,
    textbutton,
)


async def detail(page_ui, r):
    with dialog_box() as dialog, ui.card().classes("editor detail"):
        box = ui.column().classes("w-full")
        button("Закрыть", dialog.close).classes("ml-auto")
    dialog.on("hide", dialog.delete)
    dialog.open()
    if not r.get("id"):
        with box:
            message = ui.label("Получаем описание и сведения об авторе…").classes("muted")
        r = await page_ui.request("GET", "/works/" + r["work_key"], error=message)
        if not r or box.is_deleted:
            return
        box.clear()
    with box:
        with ui.row().classes("detail-head w-full"):
            cover(r)
            with ui.column().classes("flex-1 gap-2 min-w-0"):
                ui.label(r["title"]).classes("section-title")
                ui.label(r["author"] or "Автор не указан").classes("book-name")
                ui.label(details_line(r)).classes("muted")
                ui.label(external_label(r)).classes("muted")
                if r.get("pages"):
                    ui.label("Страницы указаны по медиане изданий Open Library.").classes("muted")
                if r.get("work_key"):
                    ui.link(r["work_key"], "https://openlibrary.org/works/" + r["work_key"], new_tab=True)
        if r.get("subjects"):
            ui.label("Темы Open Library   ·   " + ", ".join(r["subjects"])).classes("muted")
        if r.get("description"):
            ui.label(r["description"]).classes("prose")
        if r.get("birth_date") or r.get("death_date") or r.get("bio"):
            ui.label("Об авторе").classes("book-name")
            ui.label(" — ".join(v for v in [r.get("birth_date"), r.get("death_date")] if v)).classes("muted")
            if r.get("bio"):
                ui.label(r["bio"]).classes("prose")
        if r.get("status"):
            ui.label("Моя запись").classes("book-name")
            ui.label(
                "   ·   ".join(
                    x
                    for x in [
                        r["status"],
                        day(r["finished_on"]) if r["finished_on"] else "",
                        f"Оценка {r['rating']} из 5" if r["rating"] else "Без оценки",
                    ]
                    if x
                )
            )
            if r["review"]:
                ui.label(r["review"]).classes("prose")


def confirm_remove(page_ui, r, refresh):
    with dialog_box() as dialog, ui.card().classes("editor"):
        ui.label("Удалить из библиотеки?").classes("section-title")
        ui.label(r["title"]).classes("book-name")
        ui.label("Оценка и отзыв будут удалены. Книга останется в общем каталоге.").classes("muted")
        error = ui.label("").classes("error")

        async def remove():
            if await page_ui.request("DELETE", f"/library/{r['id']}", error=error):
                dialog.close()
                await refresh()
                page_ui.notify("Запись удалена", color="primary")

        with ui.row().classes("ml-auto gap-2"):
            button("Отмена", dialog.close)
            button("Удалить", remove, primary=True).props("color=negative")
    dialog.on("hide", dialog.delete)
    dialog.open()


def edit(page_ui, r, refresh, *, new=False):
    with dialog_box() as dialog, ui.card().classes("editor"):
        ui.label("Добавление книги" if new else "Редактирование записи").classes("section-title")
        ui.label(r["title"]).classes("book-name")
        authors = r.get("authors") or []
        author = genre = None
        if len(authors) > 1 and not r.get("id"):
            author = select({i: a["name"] for i, a in enumerate(authors)}, "Автор произведения", 0, "w-full")
        else:
            ui.label(r["author"] or "Автор не указан").classes("muted")
        if not r.get("id"):
            if r.get("subjects"):
                ui.label("Темы Open Library   ·   " + ", ".join(r["subjects"][:6])).classes("muted")
            genre = select(
                ["Не определён", *page_ui.genres], "Жанр в общем каталоге", "Не определён", "w-full"
            )
            ui.label("Автор и жанр сохранятся для всех пользователей каталога.").classes("muted")
        status = select(list(STATUSES), "Статус чтения", r.get("status") or STATUSES[0], "w-full")
        rating = select(
            {0: "Без оценки", **{i: str(i) for i in range(1, 6)}},
            "Моя оценка",
            r.get("rating") or 0,
            "w-full",
        )
        finish = Calendar("Дата завершения", r.get("finished_on") or date.today().isoformat())
        finish.trigger.set_visibility(status.value == STATUSES[2])
        status.on_value_change(lambda e: finish.trigger.set_visibility(e.value == STATUSES[2]))
        review = (
            ui.textarea("Личный отзыв", value=r.get("review") or "")
            .props("outlined maxlength=5000 counter rows=4")
            .classes("w-full")
        )
        message = ui.label("").classes("error")

        async def save():
            fields = dict(
                status=status.value,
                rating=rating.value or None,
                review=review.value,
                finished_on=finish.value if status.value == STATUSES[2] else None,
            )
            submit.disable()
            message.classes(remove="error", add="muted")
            message.set_text("Сохраняем запись…")
            if new:
                payload = dict(entry=fields)
                if r.get("id"):
                    payload["book_id"] = r["id"]
                else:
                    payload.update(
                        work_key=r["work_key"],
                        author_index=author.value if author else 0,
                        genre=genre.value if genre.value in page_ui.genres else None,
                    )
                result = await page_ui.request("POST", "/library", body=payload, error=message)
            else:
                result = await page_ui.request("PUT", f"/library/{r['id']}", body=fields, error=message)
            if result:
                if not dialog.is_deleted:
                    dialog.close()
                if new:
                    r.update(fields, id=result["id"])
                await refresh()
                page_ui.notify("Книга добавлена" if new else "Запись сохранена", color="primary")
            elif not submit.is_deleted:
                submit.enable()
                message.classes(add="error", remove="muted")

        with ui.row().classes("ml-auto gap-2"):
            button("Отмена", dialog.close)
            submit = button("Добавить" if new else "Сохранить", save, primary=True)
    dialog.on("hide", dialog.delete)
    dialog.open()


def book_title(page_ui, r):
    textbutton(r["title"], lambda: detail(page_ui, r), "book-title")
    ui.label(r["author"] or "Автор не указан").classes("muted")
