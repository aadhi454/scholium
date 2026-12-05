"""Provider-agnostic AI adapters for embeddings and structured JSON generation."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
from collections.abc import Sequence
from typing import Any, Protocol, TypeVar

import httpx
from google import genai
from google.genai import types as genai_types
from pydantic import BaseModel
from tenacity import retry, stop_after_attempt, wait_exponential

from scholium_api.config import Settings, get_settings

T = TypeVar("T", bound=BaseModel)


class AIConfigurationError(RuntimeError):
    """Raised when required AI provider credentials are missing."""


class AIProvider(Protocol):
    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        temperature: float = 0.2,
    ) -> T: ...


class GeminiAIProvider:
    """Google Gemini adapter via google-genai SDK."""

    def __init__(self, settings: Settings) -> None:
        api_key = settings.google_api_key.get_secret_value() if settings.google_api_key else ""
        if not api_key:
            raise AIConfigurationError(
                "GOOGLE_API_KEY is not configured. Set GOOGLE_API_KEY in .env or switch LLM_PROVIDER."
            )
        self.client = genai.Client(api_key=api_key)
        self.model = settings.gemini_model
        self.embedding_model = settings.gemini_embedding_model
        self.dimensions = settings.embedding_dimensions

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=8), reraise=True)
    def _embed_sync(self, contents: list[str], task_type: str) -> list[list[float]]:
        resp = self.client.models.embed_content(
            model=self.embedding_model,
            contents=contents,
            config=genai_types.EmbedContentConfig(
                task_type=task_type,
                output_dimensionality=self.dimensions,
            ),
        )
        return [list(e.values or []) for e in (resp.embeddings or [])]

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        batch_size = 32
        for i in range(0, len(texts), batch_size):
            batch = list(texts[i : i + batch_size])
            vectors.extend(await asyncio.to_thread(self._embed_sync, batch, "RETRIEVAL_DOCUMENT"))
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        vecs = await asyncio.to_thread(self._embed_sync, [text], "RETRIEVAL_QUERY")
        return vecs[0]

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=8), reraise=True)
    def _gen_sync(
        self, system_prompt: str, user_prompt: str, schema: type[T], temperature: float
    ) -> T:
        resp = self.client.models.generate_content(
            model=self.model,
            contents=user_prompt,
            config=genai_types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=temperature,
                response_mime_type="application/json",
                response_schema=schema,
            ),
        )
        raw = resp.text or "{}"
        return schema.model_validate_json(raw)

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        temperature: float = 0.2,
    ) -> T:
        return await asyncio.to_thread(
            self._gen_sync, system_prompt, user_prompt, schema, temperature
        )


class OpenAIProvider:
    """OpenAI / OpenAI-compatible HTTP adapter."""

    def __init__(self, settings: Settings) -> None:
        api_key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else ""
        if not api_key:
            raise AIConfigurationError("OPENAI_API_KEY is not configured.")
        self.api_key = api_key
        self.base_url = (settings.openai_base_url or "https://api.openai.com/v1").rstrip("/")
        self.model = settings.openai_model
        self.embedding_model = settings.openai_embedding_model
        self.dimensions = settings.embedding_dimensions

    async def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(f"{self.base_url}{path}", json=payload, headers=headers)
            resp.raise_for_status()
            return resp.json()

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        data = await self._post(
            "/embeddings",
            {
                "model": self.embedding_model,
                "input": list(texts),
                "dimensions": self.dimensions,
            },
        )
        return [item["embedding"] for item in data["data"]]

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_documents([text]))[0]

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        temperature: float = 0.2,
    ) -> T:
        json_schema = schema.model_json_schema()
        data = await self._post(
            "/chat/completions",
            {
                "model": self.model,
                "temperature": temperature,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": f"{user_prompt}\n\nRespond strictly with JSON matching schema:\n{json.dumps(json_schema)}",
                    },
                ],
                "response_format": {"type": "json_object"},
            },
        )
        content = data["choices"][0]["message"]["content"]
        return schema.model_validate_json(content)


class LocalExtractiveAIProvider:
    """Explicitly configured deterministic local embedding & extractive provider for offline tests/demos.

    Uses hashed token projections for embeddings and extractive grounding from source passages.
    Never selected automatically when gemini/openai is configured without a key.
    """

    def __init__(self, dimensions: int = 768) -> None:
        self.dimensions = dimensions

    def _hash_embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        tokens = re.findall(r"[a-z0-9_]{2,}", text.lower())
        if not tokens:
            return vec
        for tok in tokens:
            digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._hash_embed(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._hash_embed(text)

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        temperature: float = 0.2,
    ) -> T:
        raise NotImplementedError(
            "LocalExtractiveAIProvider delegates structured synthesis to deterministic pipeline helpers."
        )


def get_ai_provider(settings: Settings | None = None) -> AIProvider:
    cfg = settings or get_settings()
    if cfg.llm_provider == "gemini":
        return GeminiAIProvider(cfg)
    if cfg.llm_provider == "openai":
        return OpenAIProvider(cfg)
    return LocalExtractiveAIProvider(cfg.embedding_dimensions)
