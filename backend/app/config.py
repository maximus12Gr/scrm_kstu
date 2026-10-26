from pathlib import Path
import secrets

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BASE_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://stc:stc@127.0.0.1:5433/stc"
    config_dir: Path = REPO_DIR / "config"
    web_dir: Path = REPO_DIR / "web"
    network_file: Path = BASE_DIR / "data" / "network.json"

    # Шаг модели, с
    sim_dt: float = Field(0.1, gt=0)
    # Как часто (в реальных секундах) отправлять состояние в интерфейс
    broadcast_interval: float = Field(0.1, gt=0)
    # Как часто (в модельных секундах) сохранять снимок состояния в БД
    snapshot_interval: float = Field(10.0, gt=0)

    cors_origins: str = "*"

    # Начальные учётные записи (создаются, если таблица пользователей пуста)
    admin_username: str = "admin"
    admin_password: str = "admin123"
    dispatcher_username: str = "dispatcher"
    dispatcher_password: str = "dispatcher123"
    analyst_username: str = "analyst"
    analyst_password: str = "analyst123"

    # Ключ можно задать через AUTH_SECRET; без настройки действует только до перезапуска.
    auth_secret: str = Field(default_factory=lambda: secrets.token_urlsafe(32))
    auth_token_ttl_s: int = Field(28800, gt=0)


settings = Settings()
