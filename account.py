import httpx
from nicegui import ui

from library_view import library
from rating_view import rating
from search_view import catalog
from statistics_view import stats
from widgets import button

tabs = {}
VIEWS = {"library": library, "catalog": catalog, "stats": stats, "rating": rating}

SECTIONS = {
    "library": "Моя библиотека",
    "catalog": "Поиск книг",
    "stats": "Статистика",
    "rating": "Рейтинг книг",
}
DB_NAME = "PostgreSQL"


class CatalogUI:
    def __init__(self, api):
        self.api = api
        self.client = ui.context.client
        self.token = None
        self.view = "Список"
        self.frame = ui.column().classes("w-full gap-0")
        ui.timer(0.01, self.start, once=True)
        ui.timer(10, self.pulse)

    async def start(self):
        await self.client.connected()
        self.tab = self.client.tab_id
# Восстановление сеанса после F5.
        restored = tabs.get(self.tab)
        if restored and await ui.run_javascript(
            "return performance.getEntriesByType('navigation')[0]?.type === 'reload'"
        ):
            self.token, self.name = restored
            await self.open_library()
        else:
            self.login()

    async def open_library(self):
        tabs[self.tab] = (self.token, self.name)
        refs = await self.request("GET", "/references")
        if refs:
            self.genres = refs["genres"]
            await self.home()

    async def pulse(self):
        if self.token and self.client.has_socket_connection:
            await self.request("POST", "/pulse")

    def notify(self, message, color):
        with self.frame:
            ui.notify(message, color=color)

    async def request(self, method, path, *, params=None, body=None, error=None):
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.api),
            base_url="http://catalog",
            headers=headers,
            trust_env=False,
        ) as client:
            response = await client.request(method, path, params=params, json=body)
        data = response.json()
        if response.is_success:
            return data
        msg = data.get("detail", "Не удалось выполнить операцию.")
        if response.status_code == 401 and self.token:
            tabs.pop(self.tab, None)
            self.token = None
            self.login("Сеанс завершён. Войдите снова.")
        elif error is not None and not error.is_deleted:
            error.set_text(msg)
        else:
            self.notify(msg, color="negative")
        return None

    def login(self, message=""):
        self.frame.clear()
        with self.frame, ui.column().classes("login"):
            ui.label("Личный каталог книг").classes("brand")
            ui.label("Вход в библиотеку").classes("page-title")
            name = (
                ui.input("Имя пользователя")
                .props("outlined dense maxlength=48 autocomplete=username")
                .classes("w-full")
            )
            password = (
                ui.input("Пароль", password=True)
                .props("outlined dense maxlength=128 autocomplete=current-password")
                .classes("w-full")
            )
            ui.label("Для регистрации укажите имя от 2 символов и пароль от 8 символов.").classes("muted")
            error = ui.label(message).classes("error")

            async def enter(route):
                error.set_text("")
                args = dict(name=name.value.strip(), password=password.value)
                password.set_value("")
                if len(args["name"]) < 2 or len(args["password"]) < 8:
                    error.set_text("Нужно не менее 2 символов в имени и 8 в пароле.")
                    return
                reply = await self.request("POST", "/" + route, body=args, error=error)
                if not reply or error.is_deleted:
                    return
                self.token, self.name = reply["token"], reply["name"]
                await self.open_library()

            password.on("keydown.enter", lambda: enter("login"))
            with ui.row().classes("gap-2"):
                button("Войти", lambda: enter("login"), primary=True)
                button("Зарегистрироваться", lambda: enter("register"))
            ui.label(f"Локальный сервер   ·   {DB_NAME}").classes("muted")

    async def logout(self):
        await self.request("POST", "/logout")
        tabs.pop(self.tab, None)
        self.token = None
        self.login()

    async def home(self):
        self.frame.clear()
        self.nav = {}
        with self.frame:
            with ui.element("header").classes("top"), ui.column().classes("shell gap-0"):
                with ui.row().classes("brandline"):
                    ui.label("Личный каталог книг").classes("brand")
                    with ui.row().classes("items-center gap-3"):
                        ui.label(self.name + "   ·   " + DB_NAME).classes("muted")
                        button("Выйти", self.logout, small=True)
                with ui.row().classes("navline"):
                    for key, title in SECTIONS.items():
                        self.nav[key] = button(title, lambda k=key: self.show(k), flat=True)
            self.body = ui.column().classes("shell main")
        await self.show("library")

    async def show(self, key):
        for k, b in self.nav.items():
            b.classes(add="active" if k == key else "", remove="" if k == key else "active")
        self.body.clear()
        with self.body:
            await VIEWS[key](self)
