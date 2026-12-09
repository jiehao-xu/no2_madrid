"""Configuración validada; las variables de entorno prevalecen sobre .env."""

from pathlib import Path
from typing import Literal
import re

from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="NO2_API_", env_file=".env", extra="ignore", populate_by_name=True)
    environment: Literal["development", "test", "production"] = "development"
    processed_dir: Path = Path(__file__).resolve().parents[3] / "data/processed"
    deployment_mode: Literal["operational", "snapshot", "scheduled"] = "operational"
    update_channel: Path | None = None
    api_key: SecretStr | None = None
    public_access: bool = True
    cors_origins: list[str] = Field(default_factory=list)
    allowed_hosts: list[str] = Field(default_factory=lambda: ["localhost", "127.0.0.1", "[::1]", "testserver"])
    docs_enabled: bool = True
    forecast_max_age_hours: int = Field(default=2, ge=1, le=168)
    observation_delay_hours: int = Field(default=1, ge=1, le=24)
    observation_max_age_hours: int = Field(default=3, ge=1, le=168)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    ai_provider: str = Field(default="google", validation_alias=AliasChoices("AI_PROVIDER", "NO2_API_AI_PROVIDER"))
    google_api_key: SecretStr | None = Field(default=None, validation_alias=AliasChoices("GOOGLE_API_KEY", "GEMINI_API_KEY", "NO2_API_GOOGLE_API_KEY"))
    google_model: str = Field(default="gemini-3.1-flash-lite", validation_alias=AliasChoices("GOOGLE_MODEL", "NO2_API_GOOGLE_MODEL"))
    gemini_timeout_seconds: int = Field(default=40, ge=5, le=90)
    gemini_max_retries: int = Field(default=2, ge=0, le=2)
    render_external_hostname: str | None = Field(default=None, validation_alias="RENDER_EXTERNAL_HOSTNAME")

    @model_validator(mode="after")
    def validate_security(self):
        if self.render_external_hostname:
            hostname = self.render_external_hostname.lower()
            if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?", hostname):
                raise ValueError("RENDER_EXTERNAL_HOSTNAME debe ser un hostname, sin protocolo ni comodines")
            if hostname not in self.allowed_hosts:
                self.allowed_hosts = [*self.allowed_hosts, hostname]
        if self.google_api_key is not None and not self.google_api_key.get_secret_value().strip():
            self.google_api_key = None
        if self.api_key is not None and not self.api_key.get_secret_value().strip():
            self.api_key = None
        if self.environment == "production":
            if not self.public_access and (self.api_key is None or len(self.api_key.get_secret_value()) < 32):
                raise ValueError("En producción NO2_API_API_KEY debe tener al menos 32 caracteres")
            if "*" in self.allowed_hosts or "*" in self.cors_origins:
                raise ValueError("En producción configura hosts y orígenes explícitos")
        if not self.allowed_hosts:
            raise ValueError("Debes configurar al menos un host permitido")
        return self

    @property
    def ledger_path(self):
        return self.processed_dir / "predictions/forecasts.sqlite"

    @property
    def observations_path(self):
        return self.processed_dir / "integrated/operational"
