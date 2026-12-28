from functools import lru_cache
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuración del servicio cargada estrictamente desde variables de entorno."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Identidad y logging
    app_name: str = Field(default="rpa-message-worker")
    environment: str = Field(default="development")
    log_level: str = Field(default="INFO")

    # RabbitMQ (obligatorio, sin credenciales por defecto)
    rabbitmq_url: str = Field(..., min_length=1)
    rabbitmq_queue: str = Field(default="posts.process")
    rabbitmq_dlq_exchange: str = Field(default="posts.dlx")
    rabbitmq_dlq_queue: str = Field(default="posts.dlq")

    # Base de datos (obligatorio, sin credenciales por defecto)
    database_url: str = Field(..., min_length=1)

    # API externa
    api_base_url: str = Field(default="https://jsonplaceholder.typicode.com")
    api_timeout_seconds: float = Field(default=5.0, gt=0)

    # Reintentos con backoff exponencial
    retry_max_attempts: int = Field(default=3, ge=1, le=10)
    retry_base_delay_seconds: float = Field(default=1.0, gt=0)
    retry_max_delay_seconds: float = Field(default=15.0, gt=0)

    # Servidor de health checks y dashboard
    health_host: str = Field(default="0.0.0.0")
    health_port: int = Field(default=8000, ge=1, le=65535)
    dashboard_user: str = Field(..., min_length=1)
    dashboard_password: str = Field(..., min_length=1)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Retorna la instancia singleton de configuración validada."""
    return Settings()