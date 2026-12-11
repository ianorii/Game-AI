"""
agents/smoke_llm.py - M0b standalone 2-step function-calling smoke probe (tanpa impor game).

Membaca LLM_OPENAI_URL, LLM_API_KEY, dan LLM_MODEL dari environment:
  - Langkah 1: panggil chat/completions dengan tool `run_skill(reason, name)` dan `tool_choice="auto"`.
  - Langkah 2: tambahkan pesan assistant APA ADANYA (seluruh dict `message` mentah dari respons,
    termasuk field tambahan seperti `extra_content`/`thought_signature`), lalu pesan role `"tool"`
    berisi `{"ok":true,"result":"accepted"}`, lalu panggil lagi.

Mencetak per langkah: http_status, finish_reason, nama & argumen tool_calls atau text_len,
usage tokens, latency_ms, daftar key `message` (tanpa isi sensitif), serta error_class
(`none`, `config`, `auth`, `rate_limit`, `http`, `timeout`, `truncated`, `no_tool_call`, `invalid_args`)
tanpa pernah mencetak API key.
"""

from __future__ import annotations

import copy
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_TIMEOUT_SEC = 20.0
VALID_SKILL_NAMES = ("manage_farm", "care_animals", "mill_cycle")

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
                        "enum": list(VALID_SKILL_NAMES),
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


def _collect_message_field_keys(raw_message: Dict[str, Any]) -> Dict[str, List[str]]:
    """Kumpulkan nama key pada objek `message` (dan item `tool_calls`) tanpa nilainya."""
    msg_keys = sorted(str(k) for k in raw_message.keys())
    tc_keys_set = set()
    for tc in raw_message.get("tool_calls") or []:
        if isinstance(tc, dict):
            for k in tc.keys():
                tc_keys_set.add(str(k))
            fn = tc.get("function")
            if isinstance(fn, dict):
                for fk in fn.keys():
                    tc_keys_set.add(f"function.{fk}")
    return {"message_keys": msg_keys, "tool_call_keys": sorted(tc_keys_set)}


def _validate_run_skill_call(name: Optional[str], args_val: Any) -> bool:
    """Validasi argumen tool palsu `run_skill(reason, name)`."""
    if name != "run_skill" or not isinstance(args_val, dict):
        return False
    reason = args_val.get("reason")
    skill = args_val.get("name")
    if not isinstance(reason, str) or not reason.strip():
        return False
    if skill not in VALID_SKILL_NAMES:
        return False
    return True


def _post_completion(
    endpoint: str,
    api_key: str,
    payload: Dict[str, Any],
    timeout_sec: float,
) -> Tuple[Optional[int], float, Optional[Dict[str, Any]], str, str]:
    """Kirim satu request POST chat/completions dan kembalikan (status, latency_ms, json, err_cls, err_detail)."""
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
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            http_status = getattr(resp, "status", resp.getcode())
            body_text = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = str(exc)
        return exc.code, latency_ms, None, classify_http_error(exc.code), sanitize_error_text(err_body, api_key)
    except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        reason = getattr(exc, "reason", exc)
        is_timeout = isinstance(exc, (socket.timeout, TimeoutError)) or "timed out" in str(reason).lower()
        return None, latency_ms, None, ("timeout" if is_timeout else "http"), sanitize_error_text(str(reason), api_key)

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    try:
        data = json.loads(body_text)
    except json.JSONDecodeError as exc:
        return http_status, latency_ms, None, "http", f"Invalid JSON response: {exc}"
    return http_status, latency_ms, data, "none", ""


def _analyze_response(
    step_num: int,
    http_status: Optional[int],
    latency_ms: float,
    data: Optional[Dict[str, Any]],
    net_err_cls: str,
    net_err_detail: str,
    expect_tool_call: bool,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Analisis respons 1 langkah -> (step_report, raw_assistant_message)."""
    if net_err_cls != "none" or data is None:
        return {
            "step": step_num,
            "http_status": http_status,
            "finish_reason": None,
            "tool_calls": [],
            "text_len": 0,
            "message_keys": [],
            "tool_call_keys": [],
            "usage": {},
            "latency_ms": latency_ms,
            "error_class": net_err_cls,
            "error_detail": net_err_detail,
        }, None

    choices = data.get("choices") or []
    choice = choices[0] if choices else {}
    finish_reason = choice.get("finish_reason")
    raw_message = choice.get("message")
    if not isinstance(raw_message, dict):
        raw_message = {}

    field_keys = _collect_message_field_keys(raw_message)
    raw_content = raw_message.get("content")
    text_len = len(raw_content) if isinstance(raw_content, str) else 0
    raw_tool_calls = raw_message.get("tool_calls") or []

    parsed_calls: List[Dict[str, Any]] = []
    args_invalid = False
    first_call_id: Optional[str] = None
    for idx, tc in enumerate(raw_tool_calls):
        if not isinstance(tc, dict):
            args_invalid = True
            continue
        if idx == 0:
            tc_id = tc.get("id")
            first_call_id = tc_id if isinstance(tc_id, str) and tc_id.strip() else "call_smoke_1"
        fn = tc.get("function") or {}
        fn_name = fn.get("name")
        args_raw = fn.get("arguments", "{}")
        if isinstance(args_raw, str):
            try:
                args_val: Any = json.loads(args_raw)
            except json.JSONDecodeError:
                args_val = args_raw
                args_invalid = True
        else:
            args_val = args_raw
        if fn_name == "run_skill" and not _validate_run_skill_call(fn_name, args_val):
            args_invalid = True
        elif fn_name != "run_skill":
            args_invalid = True
        parsed_calls.append({"id": tc.get("id"), "name": fn_name, "arguments": args_val})

    usage_raw = data.get("usage") or {}
    usage = {
        "prompt_tokens": usage_raw.get("prompt_tokens"),
        "completion_tokens": usage_raw.get("completion_tokens"),
        "total_tokens": usage_raw.get("total_tokens"),
    }

    error_class = "none"
    error_detail = ""
    if finish_reason == "length" and not parsed_calls and text_len == 0:
        error_class = "truncated"
    elif expect_tool_call:
        if not parsed_calls:
            error_class = "truncated" if finish_reason == "length" else "no_tool_call"
        elif args_invalid:
            error_class = "invalid_args"
    else:
        if parsed_calls and args_invalid:
            error_class = "invalid_args"
        elif finish_reason == "length" and text_len == 0 and not parsed_calls:
            error_class = "truncated"
        elif text_len == 0 and not parsed_calls:
            error_class = "http"
            error_detail = "Step 2 assistant response empty (no text and no tool_calls)"

    report: Dict[str, Any] = {
        "step": step_num,
        "http_status": http_status,
        "finish_reason": finish_reason,
        "tool_calls": parsed_calls,
        "text_len": text_len,
        "message_keys": field_keys["message_keys"],
        "tool_call_keys": field_keys["tool_call_keys"],
        "usage": usage,
        "latency_ms": latency_ms,
        "error_class": error_class,
        "first_tool_call_id": first_call_id,
    }
    if error_detail:
        report["error_detail"] = error_detail
    return report, copy.deepcopy(raw_message)


def run_smoke_probe(timeout_sec: float = DEFAULT_TIMEOUT_SEC) -> Tuple[int, Dict[str, Any]]:
    """Execute 2-step OpenAI-compatible tool-call smoke test preserving raw assistant message."""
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
            "steps": [],
            "error_class": "config",
            "error_detail": f"Missing required env var(s): {', '.join(missing)}",
        }

    endpoint = resolve_completions_url(raw_url)
    messages: List[Dict[str, Any]] = [
        {
            "role": "system",
            "content": "Kamu adalah agen Pak Tani. Gunakan tool yang tersedia saat diminta lalu konfirmasi singkat setelah hasil tool diterima.",
        },
        {
            "role": "user",
            "content": (
                "Kontrak batch 1 dibuka: tolong jalankan skill `manage_farm` sekarang "
                "dengan memanggil tool `run_skill`."
            ),
        },
    ]

    # Langkah 1: Panggil dengan tool palsu run_skill + tool_choice="auto"
    payload_1 = {
        "model": model,
        "messages": messages,
        "tools": DUMMY_TOOLS,
        "tool_choice": "auto",
        "max_tokens": 1024,
    }
    st1, lat1, data1, net1_cls, net1_det = _post_completion(endpoint, api_key, payload_1, timeout_sec)
    step1_rep, raw_msg1 = _analyze_response(1, st1, lat1, data1, net1_cls, net1_det, expect_tool_call=True)
    if step1_rep["error_class"] != "none" or raw_msg1 is None:
        return 1, {"steps": [step1_rep], "error_class": step1_rep["error_class"]}

    # Langkah 2: Simpan & kirim kembali objek pesan assistant APA ADANYA (tanpa rekonstruksi),
    # diikuti hasil tool ber-id sama.
    messages_step2 = list(messages) + [
        raw_msg1,
        {
            "role": "tool",
            "tool_call_id": step1_rep.get("first_tool_call_id") or "call_smoke_1",
            "content": json.dumps({"ok": True, "result": "accepted"}),
        },
    ]
    payload_2 = {
        "model": model,
        "messages": messages_step2,
        "tools": DUMMY_TOOLS,
        "tool_choice": "auto",
        "max_tokens": 1024,
    }
    st2, lat2, data2, net2_cls, net2_det = _post_completion(endpoint, api_key, payload_2, timeout_sec)
    step2_rep, _ = _analyze_response(2, st2, lat2, data2, net2_cls, net2_det, expect_tool_call=False)

    final_err = step2_rep["error_class"]
    return (0 if final_err == "none" else 1), {"steps": [step1_rep, step2_rep], "error_class": final_err}


def main() -> int:
    exit_code, report = run_smoke_probe()
    if not report.get("steps"):
        print(f"error_class={report.get('error_class')}")
        if report.get("error_detail"):
            print(f"error_detail={report['error_detail']}")
        return exit_code

    for st in report["steps"]:
        n = st["step"]
        print(f"--- STEP {n} ---")
        print(f"http_status={st.get('http_status')}")
        print(f"finish_reason={st.get('finish_reason')}")
        print(f"tool_calls={json.dumps(st.get('tool_calls', []), ensure_ascii=False)}")
        print(f"text_len={st.get('text_len', 0)}")
        print(f"message_keys={json.dumps(st.get('message_keys', []), ensure_ascii=False)}")
        print(f"tool_call_keys={json.dumps(st.get('tool_call_keys', []), ensure_ascii=False)}")
        print(f"tokens={json.dumps(st.get('usage', {}), ensure_ascii=False)}")
        print(f"latency_ms={st.get('latency_ms')}")
        print(f"error_class={st.get('error_class')}")
        if st.get("error_detail"):
            print(f"error_detail={st['error_detail']}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
