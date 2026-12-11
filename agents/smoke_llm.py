"""
agents/smoke_llm.py - M0 standalone function-calling smoke probe (without game imports).

Reads LLM_OPENAI_URL, LLM_API_KEY, and LLM_MODEL from environment variables, sends one
chat/completions request with dummy tool `run_skill(reason, name)` and `tool_choice="auto"`,
and prints HTTP status, finish_reason, tool_calls (JSON), token counts, latency, and
error classification without ever printing the API key.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_TIMEOUT_SEC = 20.0

DUMMY_TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "run_skill",
            "description": "Jalankan skill HTN NPC di desa untuk menyelesaikan tugas kontrak.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": "Alasan singkat <= 25 kata sebelum menjalankan skill.",
                    },
                    "name": {
                        "type": "string",
                        "enum": ["manage_farm", "care_animals", "mill_cycle"],
                        "description": "Nama skill HTN yang akan dijalankan.",
                    },
                },
                "required": ["reason", "name"],
            },
        },
    }
]


def resolve_completions_url(raw_url: str) -> str:
    """Normalize base URL or full chat/completions URL into an exact endpoint."""
    url = raw_url.strip().rstrip("/")
    if url.endswith("/chat/completions"):
        return url
    return f"{url}/chat/completions"


def classify_http_error(status_code: int) -> str:
    """Classify non-2xx HTTP status into auth/rate_limit/http."""
    if status_code in (401, 403):
        return "auth"
    if status_code == 429:
        return "rate_limit"
    return "http"


def sanitize_error_text(text: str, api_key: str) -> str:
    """Ensure API key never leaks in printed error messages."""
    if api_key:
        text = text.replace(api_key, "***REDACTED***")
    return text[:240]


def run_smoke_probe(timeout_sec: float = DEFAULT_TIMEOUT_SEC) -> Tuple[int, Dict[str, Any]]:
    """Execute one OpenAI-compatible tool-call smoke request and return (exit_code, report)."""
    raw_url = os.environ.get("LLM_OPENAI_URL", "").strip()
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    model = os.environ.get("LLM_MODEL", "").strip()

    missing = [
        name
        for name, val in (
            ("LLM_OPENAI_URL", raw_url),
            ("LLM_API_KEY", api_key),
            ("LLM_MODEL", model),
        )
        if not val
    ]
    if missing:
        return 2, {
            "http_status": None,
            "finish_reason": None,
            "tool_calls": [],
            "usage": {},
            "latency_ms": 0.0,
            "error_class": "config",
            "error_detail": f"Missing required env var(s): {', '.join(missing)}",
        }

    endpoint = resolve_completions_url(raw_url)
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": "Kamu adalah agen Pak Tani. Gunakan tool yang tersedia saat diminta.",
            },
            {
                "role": "user",
                "content": (
                    "Kontrak batch 1 dibuka: tolong jalankan skill `manage_farm` sekarang "
                    "dengan memanggil tool `run_skill`."
                ),
            },
        ],
        "tools": DUMMY_TOOLS,
        "tool_choice": "auto",
        "max_tokens": 1024,
    }

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )

    t0 = time.perf_counter()
    http_status: Optional[int] = None
    body_text = ""
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            http_status = getattr(resp, "status", resp.getcode())
            body_text = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = str(exc)
        return 1, {
            "http_status": exc.code,
            "finish_reason": None,
            "tool_calls": [],
            "usage": {},
            "latency_ms": latency_ms,
            "error_class": classify_http_error(exc.code),
            "error_detail": sanitize_error_text(err_body, api_key),
        }
    except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        reason = getattr(exc, "reason", exc)
        is_timeout = isinstance(exc, (socket.timeout, TimeoutError)) or "timed out" in str(reason).lower()
        return 1, {
            "http_status": None,
            "finish_reason": None,
            "tool_calls": [],
            "usage": {},
            "latency_ms": latency_ms,
            "error_class": "timeout" if is_timeout else "http",
            "error_detail": sanitize_error_text(str(reason), api_key),
        }

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    try:
        data = json.loads(body_text)
    except json.JSONDecodeError as exc:
        return 1, {
            "http_status": http_status,
            "finish_reason": None,
            "tool_calls": [],
            "usage": {},
            "latency_ms": latency_ms,
            "error_class": "http",
            "error_detail": f"Invalid JSON response: {exc}",
        }

    choices = data.get("choices") or []
    choice = choices[0] if choices else {}
    finish_reason = choice.get("finish_reason")
    message = choice.get("message") or {}
    raw_tool_calls = message.get("tool_calls") or []
    parsed_calls: List[Dict[str, Any]] = []
    for tc in raw_tool_calls:
        fn = tc.get("function") or {}
        args_raw = fn.get("arguments", "{}")
        if isinstance(args_raw, str):
            try:
                args_val: Any = json.loads(args_raw)
            except json.JSONDecodeError:
                args_val = args_raw
        else:
            args_val = args_raw
        parsed_calls.append({"name": fn.get("name"), "arguments": args_val})

    usage = data.get("usage") or {}
    error_class = "none"
    exit_code = 0
    if finish_reason == "length" and not parsed_calls:
        error_class = "truncated"
        exit_code = 1
    elif not parsed_calls:
        error_class = "no_tool_call"
        exit_code = 1

    return exit_code, {
        "http_status": http_status,
        "finish_reason": finish_reason,
        "tool_calls": parsed_calls,
        "usage": {
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "total_tokens": usage.get("total_tokens"),
        },
        "latency_ms": latency_ms,
        "error_class": error_class,
    }


def main() -> int:
    exit_code, report = run_smoke_probe()
    print(f"http_status={report.get('http_status')}")
    print(f"finish_reason={report.get('finish_reason')}")
    print(f"tool_calls={json.dumps(report.get('tool_calls', []), ensure_ascii=False)}")
    print(f"tokens={json.dumps(report.get('usage', {}), ensure_ascii=False)}")
    print(f"latency_ms={report.get('latency_ms')}")
    print(f"error_class={report.get('error_class')}")
    if report.get("error_detail"):
        print(f"error_detail={report['error_detail']}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())

