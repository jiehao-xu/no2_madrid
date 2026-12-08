"""Contrato del proveedor y simulación explícita, sin credenciales en errores."""

import logging
from time import sleep
from typing import Protocol
from urllib.parse import quote

import requests

from no2_madrid.api.schemas.assistant import AssistantNarrative

LOGGER = logging.getLogger("no2_madrid.api")


class ProviderUnavailable(Exception):
    pass


class AssistantClient(Protocol):
    provider: str
    model: str

    def generate(self, payload: dict) -> AssistantNarrative: ...


class GeminiClient:
    provider = "google"

    def __init__(self, settings):
        self.model = settings.google_model
        self.key = settings.google_api_key
        self.timeout = settings.gemini_timeout_seconds
        self.retries = settings.gemini_max_retries

    def generate(self, payload: dict) -> AssistantNarrative:
        if self.key is None:
            raise ProviderUnavailable()
        for attempt in range(self.retries + 1):
            try:
                response = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{quote(self.model, safe='')}:generateContent",
                    headers={"x-goog-api-key": self.key.get_secret_value()}, json=payload,
                    timeout=(10, self.timeout))
            except requests.RequestException:
                # Un timeout puede ocurrir después de generar una respuesta de pago.
                # No repetimos solicitudes con resultado desconocido.
                raise ProviderUnavailable() from None
            if response.status_code in (429, 500, 502, 503, 504) and attempt < self.retries:
                delay = float(2 ** attempt)
                retry_after = response.headers.get("Retry-After")
                if isinstance(retry_after, str) and retry_after.isdigit():
                    delay = max(delay, float(retry_after))
                # No bloquear el endpoint por esperas largas indicadas por el proveedor.
                if delay > 10:
                    raise ProviderUnavailable()
                LOGGER.warning("gemini_retry status=%s attempt=%s", response.status_code, attempt + 1)
                sleep(delay)
                continue
            if response.status_code != 200:
                LOGGER.warning("gemini_unavailable status=%s", response.status_code)
                raise ProviderUnavailable()
            try:
                candidate = response.json().get("candidates", [{}])[0]
                if candidate.get("finishReason") != "STOP":
                    raise ProviderUnavailable()
                text = "".join(part.get("text", "") for part in candidate.get("content", {}).get("parts", [])
                               if not part.get("thought"))
                return AssistantNarrative.model_validate_json(text)
            except (ValueError, IndexError, TypeError, AttributeError):
                raise ProviderUnavailable() from None
        raise ProviderUnavailable()


class MockClient:
    provider = "mock"
    model = "fixture-v1"

    def generate(self, payload: dict) -> AssistantNarrative:
        return AssistantNarrative(
            summary="Simulación de pruebas: esta respuesta no procede de Gemini.",
            outdoor_guidance="El modo mock no genera recomendaciones ni predicciones.",
            drivers_explanation="Respuesta fija para comprobar el contrato del asistente.",
            limitations=["Proveedor mock activado explícitamente; sin llamada a una IA real."])


def get_client(settings) -> AssistantClient:
    if settings.ai_provider.lower() == "mock":
        return MockClient()
    if settings.ai_provider.lower() in ("google", "gemini"):
        if settings.google_api_key is None:
            raise ProviderUnavailable()
        return GeminiClient(settings)
    raise ProviderUnavailable()
