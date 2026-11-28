"""Configuración del backend de negocio. Independiente de ``app.config``."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class BusinessSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    BUSINESS_DB_PATH: str = "business_backend/business.db"
    # Secreto compartido con el estimador para firmar el JWT del usuario (HS256).
    AI_SERVICE_SECRET: SecretStr = SecretStr("")
    # Token de servicio a servicio para la API interna. No es el token de un usuario.
    BUSINESS_INTERNAL_TOKEN: SecretStr = SecretStr("")
    # Presupuestos históricos: carpeta a cargar al arrancar (opcional) y raíz permitida al importar.
    BUSINESS_BUDGETS_DIR: str = ""
    BUSINESS_CORPUS_ROOT: str = str(Path(__file__).resolve().parents[1] / "data" / "corpus")
    # Importación por HTTP: solo desarrollo.
    BUSINESS_ALLOW_IMPORT: bool = False
    # Estimador al que se le pide lanzar ingestas.
    ESTIMATOR_URL: str = "http://localhost:8000"
    # Token de servicio de la API de ingesta del estimador (= INGESTION_SERVICE_TOKEN allí).
    ESTIMATOR_INGESTION_TOKEN: SecretStr = SecretStr("")
    USER_TOKEN_MINUTES: int = Field(15, gt=0)

    @model_validator(mode="after")
    def secrets_are_long(self) -> BusinessSettings:
        if len(self.AI_SERVICE_SECRET.get_secret_value()) < 32:
            raise ValueError("AI_SERVICE_SECRET debe tener al menos 32 caracteres.")
        if len(self.BUSINESS_INTERNAL_TOKEN.get_secret_value()) < 32:
            raise ValueError("BUSINESS_INTERNAL_TOKEN debe tener al menos 32 caracteres.")
        return self


@lru_cache
def get_business_settings() -> BusinessSettings:
    return BusinessSettings()
