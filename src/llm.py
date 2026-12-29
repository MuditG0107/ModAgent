import os
import random
import time
from typing import Callable, TypeVar

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types
from pydantic import BaseModel

from src.security import APP_ROOT

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODEL = "gemini-3.5-flash-lite"


class LLMClient:
    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        load_dotenv(APP_ROOT / ".env", override=False)
        self.api_key = (api_key if api_key is not None else os.getenv("GEMINI_API_KEY", "")).strip()
        self.model = (model if model is not None else os.getenv("GEMINI_MODEL", DEFAULT_MODEL)).strip() or DEFAULT_MODEL
        self._client: genai.Client | None = None
        if self.api_key and self.api_key != "your_gemini_api_key_here":
            self._client = genai.Client(api_key=self.api_key)

    @property
    def is_configured(self) -> bool:
        return self._client is not None

    def update_config(self, model: str | None = None, api_key: str | None = None) -> None:
        if model and model.strip():
            self.model = model.strip()
        if api_key is not None:
            clean_key = api_key.strip()
            self.api_key = clean_key
            self._client = genai.Client(api_key=clean_key) if clean_key else None

    def _call_with_retry(self, fn: Callable[[], str], max_retries: int = 5) -> str:
        last_err: errors.APIError | None = None
        for attempt in range(max_retries):
            try:
                return fn()
            except errors.APIError as err:
                msg = str(err).upper()
                code = getattr(err, "code", None)
                retryable = code in {429, 503} or "RESOURCE_EXHAUSTED" in msg or "429" in msg
                if not retryable or attempt == max_retries - 1:
                    raise
                last_err = err
                delay = min(1.5 * (2 ** attempt) + random.uniform(0.1, 0.7), 30.0)
                time.sleep(delay)
        raise last_err if last_err is not None else RuntimeError("LLM request failed after retries.")

    def _require_client(self) -> genai.Client:
        if self._client is None:
            raise RuntimeError("GEMINI_API_KEY is not configured. Add it in .env or UI settings.")
        return self._client

    def generate_structured(
        self,
        prompt: str,
        schema: type[T],
        system_instruction: str = "",
        temperature: float = 0.2,
    ) -> T:
        client = self._require_client()
        config = types.GenerateContentConfig(
            system_instruction=system_instruction or None,
            temperature=temperature,
            response_mime_type="application/json",
            response_schema=schema,
        )

        def _invoke() -> str:
            resp = client.models.generate_content(model=self.model, contents=prompt, config=config)
            return resp.text or ""

        raw = self._call_with_retry(_invoke)
        return schema.model_validate_json(raw)

    def generate_text(
        self,
        prompt: str,
        system_instruction: str = "",
        temperature: float = 0.2,
    ) -> str:
        client = self._require_client()
        config = types.GenerateContentConfig(
            system_instruction=system_instruction or None,
            temperature=temperature,
        )

        def _invoke() -> str:
            resp = client.models.generate_content(model=self.model, contents=prompt, config=config)
            return resp.text or ""

        return self._call_with_retry(_invoke)
