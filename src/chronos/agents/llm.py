"""내 PC 에서 도는 언어 모델(Ollama) 연결. 경기 정보를 외부로 보내지 않는다."""

import ipaddress
import os
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx2
from dotenv import dotenv_values

from chronos.paths import ROOT

DEFAULT_URL = "http://127.0.0.1:11434"
TIMEOUT_S = 120.0  # 그래픽카드 없이 CPU 로 도는 경우까지 본 한 번 호출 제한
MAX_TOKENS = 900


class LLMError(RuntimeError):
    """모델이 꺼져 있거나, 없거나, 제한 시간을 넘겼거나, 답의 모양이 다르다."""


class LLMClient(Protocol):
    model: str

    def generate(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
        """schema 모양의 JSON 문자열. 실패하면 LLMError."""
        ...


def _is_local(url: str) -> bool:
    parts = urlsplit(url)
    if parts.scheme != "http" or not parts.hostname:
        return False
    if parts.hostname == "localhost":
        return True
    try:
        return ipaddress.ip_address(parts.hostname).is_loopback
    except ValueError:
        return False


class OllamaClient:
    def __init__(
        self,
        model: str,
        base_url: str = DEFAULT_URL,
        *,
        transport: httpx2.BaseTransport | None = None,
        think: bool = False,
        max_tokens: int = MAX_TOKENS,
        context: int | None = None,
    ):
        if not model:
            raise ValueError("LLM_MODEL 이 비어 있음")
        if not _is_local(base_url):
            raise ValueError("OLLAMA_BASE_URL 은 이 PC 주소만 쓸 수 있음")
        self.model = model
        self._url = base_url.rstrip("/") + "/api/chat"
        self._transport = transport
        self._think, self._max_tokens, self._context = think, max_tokens, context

    def generate(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
        body = {
            "model": self.model,
            "messages": messages,
            "format": schema,
            "stream": False,
            # 생각하는 모델(qwen3 등)이 생각만 하다 글자 수를 다 쓰고 빈 답을 내는 일을 막는다
            "think": self._think,
            "options": {
                "temperature": 0,
                "seed": 0,
                "num_predict": self._max_tokens,
                # 비우면 모델 기본값. 긴 자료는 앞부분이 말없이 잘리므로 크게 잡는다
                **({"num_ctx": self._context} if self._context else {}),
            },
        }
        try:
            # trust_env=False: 프록시 설정이 있어도 바깥으로 나가지 않게 한다
            with httpx2.Client(
                timeout=TIMEOUT_S, trust_env=False, transport=self._transport
            ) as http:
                response = http.post(self._url, json=body)
                response.raise_for_status()
                content = response.json()["message"]["content"]
        except (httpx2.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise LLMError(type(exc).__name__) from exc
        if not isinstance(content, str):
            raise LLMError("empty_content")
        return content


def client_from_env() -> LLMClient | None:
    """LLM_PROVIDER=template(기본)이면 None. ollama 면 연결 객체."""
    local = dotenv_values(ROOT / ".env")

    def read(key: str, default: str = "") -> str:
        return (os.getenv(key) or local.get(key) or default).strip()

    provider = read("LLM_PROVIDER", "template").lower()
    if provider == "template":
        return None
    if provider != "ollama":
        raise ValueError(f"지원하지 않는 LLM_PROVIDER: {provider}")
    return OllamaClient(read("LLM_MODEL"), read("OLLAMA_BASE_URL", DEFAULT_URL))
