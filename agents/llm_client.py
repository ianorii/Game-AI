"""
agents/llm_client.py - Klien chat completions OpenAI-kompatibel (tanpa impor modul game).

- Env wajib: LLM_OPENAI_URL, LLM_API_KEY, LLM_MODEL (tanpa default model).
- Env opsional: LLM_MAX_TOKENS (default 1024), LLM_REASONING_EFFORT (hanya dikirim bila diset).
- Timeout 20 detik.
- Kelas galat: config, auth, rate_limit, http, timeout, network, truncated, no_tool_call, invalid_args.
- Selalu mengembalikan `raw_message` APA ADANYA (deepcopy) agar field tambahan (mis. `thought_signature`,
  `extra_content`) diteruskan persis ke putaran berikutnya tanpa rekonstruksi.
- Kunci API TIDAK PERNAH dicetak atau dicatat ke log.
"""

from __future__ import annotations

import copy
import json
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import httpx


DEFAULT_TIMEOUT_SEC = 20.0
DEFAULT_MAX_TOKENS = 1024


@dataclass(frozen=True)
class LLMConfig:
    openai_url: str
    api_key: str
    model: str
    max_tokens: int = DEFAULT_MAX_TOKENS
    reasoning_effort: Optional[str] = None
    timeout_sec: float = DEFAULT_TIMEOUT_SEC


@dataclass
class LLMCallResult:
    ok: bool
    http_status: Optional[int]
    finish_reason: Optional[str]
    raw_message: Dict[str, Any]
    content: str
    tool_calls: List[Dict[str, Any]]
    usage: Dict[str, Any]
    latency_ms: float
    error_class: str = "none"
    error_detail: str = ""
    raw_tool_call_count: int = 0


def resolve_completions_url(raw_url: str) -> str:
    url = raw_url.strip().rstrip("/")
    if url.endswith("/chat/completions"):
        return url
    return f"{url}/chat/completions"


def sanitize_secret(text: str, api_key: str) -> str:
    if api_key:
        text = text.replace(api_key, "***REDACTED***")
    return text[:300]


def load_llm_config_from_env(timeout_sec: float = DEFAULT_TIMEOUT_SEC) -> LLMConfig:
    """Muat konfigurasi LLM dari env; fail-fast bila URL, API_KEY, atau MODEL kosong."""
    raw_url = os.environ.get("LLM_OPENAI_URL", "").strip()
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    model = os.environ.get("LLM_MODEL", "").strip()
    missing = [
        k
        for k, v in (
            ("LLM_OPENAI_URL", raw_url),
            ("LLM_API_KEY", api_key),
            ("LLM_MODEL", model),
        )
        if not v
    ]
    if missing:
        raise ValueError(f"Env variabel LLM belum diset: {', '.join(missing)}")

    raw_max = os.environ.get("LLM_MAX_TOKENS", "").strip()
    max_tokens = DEFAULT_MAX_TOKENS
    if raw_max:
        try:
            max_tokens = max(64, int(raw_max))
        except ValueError as exc:
            raise ValueError(f"LLM_MAX_TOKENS tidak valid: '{raw_max}'") from exc

    effort = os.environ.get("LLM_REASONING_EFFORT", "").strip() or None
    return LLMConfig(
        openai_url=raw_url,
        api_key=api_key,
        model=model,
        max_tokens=max_tokens,
        reasoning_effort=effort,
        timeout_sec=float(timeout_sec),
    )


def _classify_http_status(status_code: int, body_text: str = "") -> str:
    if status_code in (401, 403):
        return "auth"
    if status_code == 400:
        low = str(body_text or "").lower()
        if "api key" in low or "api_key" in low:
            return "auth"
    if status_code == 429:
        return "rate_limit"
    return "http"


class OpenAICompatClient:
    """Klien sinkron ringan untuk endpoint OpenAI-kompatibel (/chat/completions)."""

    def __init__(self, cfg: LLMConfig, http_client: Optional[httpx.Client] = None):
        self.cfg = cfg
        self.endpoint = resolve_completions_url(cfg.openai_url)
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=httpx.Timeout(cfg.timeout_sec))

    def close(self):
        if self._owns_client:
            self._client.close()

    def chat_completion(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: str = "auto",
    ) -> LLMCallResult:
        """
        Kirim permintaan chat completions.
        Setiap item assistant dalam `messages` dikirim APA ADANYA (tidak direkonstruksi).
        """
        payload: Dict[str, Any] = {
            "model": self.cfg.model,
            "messages": messages,
            "max_tokens": self.cfg.max_tokens,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice
        if self.cfg.reasoning_effort:
            payload["reasoning_effort"] = self.cfg.reasoning_effort

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.cfg.api_key}",
        }

        t0 = time.perf_counter()
        try:
            resp = self._client.post(self.endpoint, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            lat = round((time.perf_counter() - t0) * 1000.0, 2)
            return LLMCallResult(
                ok=False,
                http_status=None,
                finish_reason=None,
                raw_message={},
                content="",
                tool_calls=[],
                usage={},
                latency_ms=lat,
                error_class="timeout",
                error_detail=sanitize_secret(str(exc), self.cfg.api_key),
            )
        except httpx.HTTPError as exc:
            lat = round((time.perf_counter() - t0) * 1000.0, 2)
            return LLMCallResult(
                ok=False,
                http_status=None,
                finish_reason=None,
                raw_message={},
                content="",
                tool_calls=[],
                usage={},
                latency_ms=lat,
                error_class="network",
                error_detail=sanitize_secret(str(exc), self.cfg.api_key),
            )

        lat = round((time.perf_counter() - t0) * 1000.0, 2)
        if resp.status_code < 200 or resp.status_code >= 300:
            return LLMCallResult(
                ok=False,
                http_status=resp.status_code,
                finish_reason=None,
                raw_message={},
                content="",
                tool_calls=[],
                usage={},
                latency_ms=lat,
                error_class=_classify_http_status(resp.status_code, resp.text),
                error_detail=sanitize_secret(resp.text, self.cfg.api_key),
            )

        try:
            data = resp.json()
        except Exception as exc:
            return LLMCallResult(
                ok=False,
                http_status=resp.status_code,
                finish_reason=None,
                raw_message={},
                content="",
                tool_calls=[],
                usage={},
                latency_ms=lat,
                error_class="http",
                error_detail=f"Invalid JSON response: {exc}",
            )

        choices = data.get("choices") or []
        choice = choices[0] if choices else {}
        finish_reason = choice.get("finish_reason")
        raw_message = choice.get("message")
        if not isinstance(raw_message, dict):
            raw_message = {}
        preserved_message = copy.deepcopy(raw_message)

        content_raw = preserved_message.get("content")
        content_txt = content_raw if isinstance(content_raw, str) else ""

        usage_raw = data.get("usage") or {}
        usage = {
            "prompt_tokens": usage_raw.get("prompt_tokens"),
            "completion_tokens": usage_raw.get("completion_tokens"),
            "total_tokens": usage_raw.get("total_tokens"),
        }

        raw_tcs = preserved_message.get("tool_calls") or []
        parsed_tcs: List[Dict[str, Any]] = []
        args_bad = False
        for idx, tc in enumerate(raw_tcs):
            if not isinstance(tc, dict):
                args_bad = True
                continue
            fn = tc.get("function") or {}
            fn_name = fn.get("name")
            args_raw = fn.get("arguments", "{}")
            if isinstance(args_raw, str):
                try:
                    args_obj = json.loads(args_raw) if args_raw.strip() else {}
                except json.JSONDecodeError:
                    args_obj = {}
                    args_bad = True
            elif isinstance(args_raw, dict):
                args_obj = dict(args_raw)
            else:
                args_obj = {}
                args_bad = True
            if not isinstance(args_obj, dict) or not isinstance(fn_name, str) or not fn_name.strip():
                args_bad = True
            parsed_tcs.append({
                "id": tc.get("id") or f"call_{idx}",
                "name": fn_name or "",
                "arguments": args_obj,
            })

        if finish_reason == "length" and not parsed_tcs and not content_txt.strip():
            return LLMCallResult(
                ok=False,
                http_status=resp.status_code,
                finish_reason=finish_reason,
                raw_message=preserved_message,
                content=content_txt,
                tool_calls=parsed_tcs,
                usage=usage,
                latency_ms=lat,
                error_class="truncated",
                error_detail="Response truncated by max_tokens before finishing.",
                raw_tool_call_count=len(raw_tcs),
            )

        if args_bad:
            return LLMCallResult(
                ok=False,
                http_status=resp.status_code,
                finish_reason=finish_reason,
                raw_message=preserved_message,
                content=content_txt,
                tool_calls=parsed_tcs,
                usage=usage,
                latency_ms=lat,
                error_class="invalid_args",
                error_detail="Tool call arguments bukan objek JSON valid.",
                raw_tool_call_count=len(raw_tcs),
            )

        if not parsed_tcs:
            return LLMCallResult(
                ok=True,
                http_status=resp.status_code,
                finish_reason=finish_reason,
                raw_message=preserved_message,
                content=content_txt,
                tool_calls=[],
                usage=usage,
                latency_ms=lat,
                error_class="no_tool_call",
                error_detail="",
                raw_tool_call_count=0,
            )

        return LLMCallResult(
            ok=True,
            http_status=resp.status_code,
            finish_reason=finish_reason,
            raw_message=preserved_message,
            content=content_txt,
            tool_calls=parsed_tcs,
            usage=usage,
            latency_ms=lat,
            error_class="none",
            raw_tool_call_count=len(raw_tcs),
        )
