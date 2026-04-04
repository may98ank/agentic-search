from __future__ import annotations

import json
import re
import time
from typing import Any, Protocol

import httpx

from app.config import Settings
from app.logging import get_logger

logger = get_logger("llm")


class LLMError(RuntimeError):
    pass


class StructuredLLM(Protocol):
    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ...


class OpenAIClient:
    def __init__(self, client: httpx.AsyncClient, settings: Settings):
        self._client = client
        self._settings = settings

    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        api_key = self._settings.openai_api_key
        if not api_key:
            raise LLMError("OpenAI API key is not configured.")

        payload: dict[str, Any] = {
            "model": self._settings.effective_openai_model_extract,
            "temperature": 0,
            "max_completion_tokens": self._settings.llm_max_output_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "response_format": {"type": "json_object"},
        }
        if json_schema:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "entity_extraction",
                    "schema": json_schema,
                },
            }

        endpoint = f"{self._settings.effective_openai_base_url.rstrip('/')}/chat/completions"
        logger.info(
            "OpenAI request model=%s user_chars=%s json_schema=%s timeout_s=%.1f",
            self._settings.effective_openai_model_extract,
            len(user_prompt),
            bool(json_schema),
            self._settings.llm_timeout_ms / 1000,
        )
        t0 = time.perf_counter()
        try:
            response = await self._client.post(
                endpoint,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=self._settings.llm_timeout_ms / 1000,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            err_txt = exc.response.text[:8000] if exc.response else ""
            logger.error(
                "OpenAI HTTP %s body=\n%s",
                exc.response.status_code if exc.response else "?",
                err_txt,
            )
            raise
        except httpx.HTTPError as exc:
            logger.error(
                "OpenAI failed after_ms=%s err=%s",
                int((time.perf_counter() - t0) * 1000),
                exc,
            )
            raise
        body = response.json()
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        usage = body.get("usage") or {}
        logger.info(
            "OpenAI ok ms=%s prompt_tokens=%s completion_tokens=%s total_tokens=%s",
            elapsed_ms,
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
            usage.get("total_tokens"),
        )
        content = self._extract_text(body)
        out = json.loads(content)
        return out

    def _extract_text(self, payload: dict[str, Any]) -> str:
        choices = payload.get("choices", [])
        if not choices:
            raise LLMError("OpenAI response did not include any choices.")
        message = choices[0].get("message", {})
        content = message.get("content")
        if isinstance(content, str):
            return self._strip_code_fences(content)
        if isinstance(content, list):
            text_parts = []
            for part in content:
                if part.get("type") == "text":
                    text_parts.append(part.get("text", ""))
            if text_parts:
                return self._strip_code_fences("".join(text_parts))
        raise LLMError("OpenAI response content was not parseable.")

    def _strip_code_fences(self, text: str) -> str:
        text = text.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?", "", text).strip()
            if text.endswith("```"):
                text = text[:-3].strip()
        return text


class GeminiClient:
    def __init__(self, client: httpx.AsyncClient, settings: Settings):
        self._client = client
        self._settings = settings

    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        api_key = self._settings.gemini_api_key
        if not api_key:
            raise LLMError("Gemini API key is not configured.")

        generation_config: dict[str, Any] = {
            "temperature": 0,
            "maxOutputTokens": self._settings.llm_max_output_tokens,
            "responseMimeType": "application/json",
        }
        if json_schema:
            generation_config["responseJsonSchema"] = json_schema

        payload = {
            "systemInstruction": {
                "parts": [{"text": system_prompt}],
            },
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": user_prompt}],
                }
            ],
            "generationConfig": generation_config,
        }

        model = self._settings.effective_gemini_model_extract
        endpoint = (
            f"{self._settings.gemini_base_url.rstrip('/')}/models/"
            f"{model}:generateContent"
        )
        logger.info(
            "Gemini request model=%s user_chars=%s timeout_s=%.1f",
            model,
            len(user_prompt),
            self._settings.llm_timeout_ms / 1000,
        )
        t0 = time.perf_counter()
        try:
            response = await self._client.post(
                endpoint,
                params={"key": api_key},
                json=payload,
                timeout=self._settings.llm_timeout_ms / 1000,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            err_txt = exc.response.text[:8000] if exc.response else ""
            logger.error(
                "Gemini HTTP %s body=\n%s",
                exc.response.status_code if exc.response else "?",
                err_txt,
            )
            raise
        except httpx.HTTPError as exc:
            logger.error(
                "Gemini failed after_ms=%s err=%s",
                int((time.perf_counter() - t0) * 1000),
                exc,
            )
            raise
        body = response.json()
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        logger.info("Gemini ok ms=%s", elapsed_ms)
        content = self._extract_text(body)
        return json.loads(content)

    def _extract_text(self, payload: dict[str, Any]) -> str:
        candidates = payload.get("candidates", [])
        if not candidates:
            raise LLMError("Gemini response did not include any candidates.")
        content = candidates[0].get("content", {})
        parts = content.get("parts", [])
        text_parts = [part.get("text", "") for part in parts if part.get("text")]
        if not text_parts:
            raise LLMError("Gemini response did not include text content.")
        text = "".join(text_parts).strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?", "", text).strip()
            if text.endswith("```"):
                text = text[:-3].strip()
        return text


def build_llm_client(settings: Settings, client: httpx.AsyncClient) -> StructuredLLM | None:
    provider = settings.selected_llm_provider()
    if provider == "openai" and settings.openai_api_key:
        return OpenAIClient(client, settings)
    if provider == "gemini" and settings.gemini_api_key:
        return GeminiClient(client, settings)
    return None
