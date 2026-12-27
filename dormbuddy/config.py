import re
from functools import lru_cache
from ipaddress import IPv4Address

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def strong_secret(value: str) -> bool:
    """Серверные секреты генерирует установщик. Отсекаем пустые и шаблонные значения."""
    return (
        32 <= len(value) <= 128 and value.isascii() and value.isprintable()
        and not any(c.isspace() for c in value) and len(set(value)) >= 15
        and not any(marker in value.lower() for marker in (
            "placeholder", "changeme", "change-me", "password", "example", "replace-me",
            "dormbuddy", "adminadmin", "testtest", "0123456789", "abcdefghij",
        ))
    )


class Settings(BaseSettings):
    # Compose и scripts/demo.py передают настройки только выбранного стенда.
    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)

    database_url: str = Field(repr=False)
    session_secret: SecretStr = Field(min_length=32)
    cookie_secure: bool = False
    server_mode: bool = False
    web_port: int = Field(default=18080, ge=1, le=65535)
    public_host: str = ""
    trusted_proxy: IPv4Address | None = None
    admin_password: SecretStr = SecretStr("")
    admin_gate: SecretStr = SecretStr("")
    dormbuddy_demo_password: SecretStr = SecretStr("")
    buddy_base_url: str = "http://127.0.0.1:8081/v1"
    buddy_model: str = "dormbuddy-local-demo"
    buddy_api_key: SecretStr = SecretStr("")
    buddy_timeout: float = Field(default=20, gt=0, le=120)

    @property
    def session_cookie(self) -> str:
        # Браузер разделяет cookie по хосту, но не по портам разных локальных стендов.
        return "__Host-dormbuddy" if self.server_mode else f"dormbuddy_v2_{self.web_port}"

    @model_validator(mode="after")
    def check_configuration(self):
        if self.session_secret.get_secret_value().startswith("demo-placeholder"):
            raise ValueError("Замени пример SESSION_SECRET случайным значением")
        if self.buddy_base_url not in {"http://127.0.0.1:8081/v1", "http://buddy:8081/v1"}:
            raise ValueError("Для демонстрации доступен только локальный Buddy")
        if self.server_mode:
            if (
                not self.cookie_secure or len(self.public_host) > 253 or not HOST.fullmatch(self.public_host)
                or not self.trusted_proxy or not self.trusted_proxy.is_private
                or self.trusted_proxy.is_loopback or self.trusted_proxy.is_unspecified
                or self.dormbuddy_demo_password.get_secret_value()
                or self.buddy_base_url != "http://buddy:8081/v1"
                or self.buddy_model != "dormbuddy-local-demo"
            ):
                raise ValueError("Проверь домен, HTTPS, адрес прокси и изоляцию серверного режима")
            try:
                url = make_url(self.database_url)
            except Exception:
                raise ValueError("Проверь подключение к серверной БД") from None
            secrets = [
                self.session_secret.get_secret_value(), self.admin_password.get_secret_value(),
                self.admin_gate.get_secret_value(), url.password or "",
            ]
            if url.get_backend_name() != "postgresql" or not all(map(strong_secret, secrets)) or len(set(secrets)) != 4:
                raise ValueError("Для сервера нужны разные случайные секреты длиной от 32 символов")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
