from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BASE_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://stc:stc@localhost:5432/stc"
    # Общие файлы настроек проекта: network.json, scenarios.json, algorithms.json
    config_dir: Path = REPO_DIR / "config"
    # Каталог веб-интерфейса, который сервер отдаёт по адресу /
    web_dir: Path = REPO_DIR / "web"

    # Шаг модели, с
    sim_dt: float = 0.1
    # Как часто (в реальных секундах) отправлять состояние в интерфейс
    broadcast_interval: float = 0.5
    # Как часто (в модельных секундах) сохранять снимок состояния в БД
    snapshot_interval: float = 10.0

    cors_origins: str = "*"

    # Начальные учётные записи (создаются, если таблица пользователей пуста)
    admin_username: str = "admin"
    admin_password: str = "admin123"
    dispatcher_username: str = "dispatcher"
    dispatcher_password: str = "dispatcher123"
    analyst_username: str = "analyst"
    analyst_password: str = "analyst123"


settings = Settings()
