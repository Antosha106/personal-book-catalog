"""NiceGUI в браузере. Вызовы проходят через маршруты FastAPI без второго процесса."""

import os
from pathlib import Path

from nicegui import app, ui

from account import CatalogUI, tabs
from api import create_api
from repository import Repository

CSS = Path(__file__).with_name("style.css").read_text(encoding="utf-8")


@ui.page("/")
def index():
    ui.add_css(CSS)
    # Заранее загрузить компонент диалога, пока запросы обложек не заняли соединения браузера.
    ui.dialog()
    ui.colors(primary="#344f40", negative="#983d33")
    CatalogUI(api)


if __name__ == "__main__":
    repo = Repository.configured()
    api = create_api(repo)

    def cleanup():
        repo.sweep()
        for tab, (token, _) in list(tabs.items()):
            if not repo.is_active(token):
                tabs.pop(tab, None)

    app.timer(5, cleanup)
    app.mount("/api", api)
    print("Откройте http://127.0.0.1:8080/ · Остановка через Ctrl+C", flush=True)
    try:
        ui.run(
            host="127.0.0.1",
            port=8080,
            title="Личный каталог книг",
            reload=False,
            language="ru",
            show=os.getenv("CATALOG_BROWSER", "1") != "0",
        )
    except KeyboardInterrupt:
        print("Сервер остановлен.")
