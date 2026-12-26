"""Общие элементы форм и списков."""

from datetime import date

from nicegui import ui

from repository import MIN_READING_DATE


def button(text, callback, *, primary=False, small=False, flat=False):
    style = "flat" if flat else "unelevated" if primary else "outline"
    b = ui.button(text, on_click=callback, color="primary").props(f'no-caps :ripple="false" {style}')
    if small:
        b.classes("action-btn").props("dense")
    return b


def number(value, digits=0):
    return "—" if value is None else f"{value:.{digits}f}".replace(".", ",")


def day(value):
    return date.fromisoformat(value).strftime("%d.%m.%Y") if value else "—"


def heading(title, description):
    with ui.column().classes("gap-1"):
        ui.label(title).classes("page-title")
        ui.label(description).classes("muted")


def select(options, label, value=None, style="field"):
    return (
        ui.select(options, value=value, label=label)
        .props("outlined dense options-dense transition-duration=0")
        .classes(style)
    )


def cover(r):
    key, image_id = r.get("work_key"), r.get("cover_id")
    with ui.element("div").classes("cover"):
        img = ui.element("img").props('loading=lazy decoding=async alt="Обложка"')
        img.props["src"] = f"/api/covers/{image_id or 0}" + (f"?work_key={key}" if key else "")


def details_line(r):
    return (
        "   ·   ".join(
            x
            for x in [
                r.get("genre"),
                str(r["year"]) if r.get("year") else None,
                f"{r['pages']} стр." if r.get("pages") else None,
            ]
            if x
        )
        or "Нет дополнительных сведений"
    )


def textbutton(label, callback, classes=""):
    with ui.element("button").classes("textbutton " + classes).on("click", callback) as element:
        ui.label(label)
    return element


def dialog_box():
    return ui.dialog().props("transition-duration=0")


def ordered_books(rows, order):
    if order == "default":
        return rows
    field = {"popular": "external_votes", "title": "title", "title_desc": "title"}.get(order, "author")

    def key(r):
        value = r.get(field)
        if isinstance(value, str):
            return value.casefold().replace("ё", "е")
        return value

    known = [r for r in rows if r.get(field)]
    unknown = [r for r in rows if not r.get(field)]
    return sorted(known, key=key, reverse=order in ("popular", "author_desc", "title_desc")) + unknown


def external_label(r):
    if r.get("external_rating") is None:
        return "Open Library · нет данных об оценке"
    return f"Open Library · {number(r['external_rating'], 2)} из 5 · голосов {r['external_votes']}"


class Calendar:
    def __init__(self, label, value=None):
        self.value = value
        self.label = label
        self.trigger = button("", self.open).classes("date-button")
        self.set(value)
        self.bounds = lambda: (None, None)
        self.changed = None

    def set(self, value):
        self.value = value
        self.trigger.set_text(self.label + "  ·  " + (day(value) if value else "любая дата"))

    def open(self):
        low, high = self.bounds()
        high = high or date.today().isoformat()
        low = max(low or "", MIN_READING_DATE.isoformat())
        # Проверка даты перед открытием календаря.
        selected = self.value if self.value and low <= self.value <= high else None
        with dialog_box() as dialog, ui.card().classes("calendar"):
            ui.label(self.label).classes("book-name")
            cal = ui.date(selected).props('minimal :animated="false" first-day-of-week=1')
            lo, hi = low.replace("-", "/"), high.replace("-", "/")
            cal.props[":options"] = f"d => d >= '{lo}' && d <= '{hi}'"
            cal.props["navigation-min-year-month"] = lo[:7]
            cal.props["navigation-max-year-month"] = hi[:7]
            cal.props["default-year-month"] = (selected or high).replace("-", "/")[:7]

            async def choose(e):
                if e.value and low <= e.value <= high:
                    self.set(e.value)
                    dialog.close()
                    if self.changed:
                        await self.changed()

            cal.on_value_change(choose)
            button("Закрыть", dialog.close, small=True).classes("ml-auto")
        dialog.on("hide", dialog.delete)
        dialog.open()


def paginate(rows, page, draw):
    if len(rows) > 12:
        with ui.row().classes("items-center gap-3 pb-3"):
            if page:
                button("Назад", lambda: draw(page - 1), small=True)
            ui.label(f"{page * 12 + 1}–{min(page * 12 + 12, len(rows))} из {len(rows)}").classes("muted")
            if len(rows) > page * 12 + 12:
                button("Далее", lambda: draw(page + 1), small=True)
    return rows[page * 12 : page * 12 + 12]
