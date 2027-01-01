"""Provider-neutral local chat gateway for an OpenAI-compatible llama.cpp server."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class ModelUnavailable(RuntimeError):
    """Raised when the configured local model server cannot answer."""


def _base_url() -> str:
    return os.getenv("LLM_BASE_URL", "http://127.0.0.1:8090/v1").rstrip("/")


def _model_name() -> str:
    return os.getenv("LLM_MODEL", "safwat-arabic-local")


def _auth_headers() -> dict[str, str]:
    headers = {"Accept": "application/json"}
    key_path = Path.home() / ".config" / "safwat-ai.llama-key"
    try:
        key = key_path.read_text(encoding="utf-8").strip()
    except OSError:
        key = ""
    if key:
        headers["Authorization"] = "Bearer " + key
    return headers


def model_status() -> dict[str, object]:
    model_file = Path.home() / "SAFWAT-AI" / "models" / "RightNow-Arabic-0.5B-Turbo-q4_k_m.gguf"
    model_ready = (model_file.is_file() and model_file.stat().st_size >= 400_000_000
                   and not model_file.with_name(model_file.name + ".aria2").exists())
    request = Request(_base_url() + "/models", headers=_auth_headers())
    try:
        with urlopen(request, timeout=2) as response:
            payload = json.loads(response.read())
        models = payload.get("data", []) if isinstance(payload, dict) else []
        return {
            "available": True,
            "model_file_ready": model_ready,
            "provider": "llama.cpp",
            "model": _model_name(),
            "loaded_models": [item.get("id") for item in models if isinstance(item, dict)],
            "base_url": _base_url(),
        }
    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
        return {
            "available": False,
            "model_file_ready": model_ready,
            "provider": "llama.cpp",
            "model": _model_name(),
            "loaded_models": [],
            "base_url": _base_url(),
        }


def chat(message: str, history: list[dict[str, str]] | None = None, system_prompt: str | None = None, max_tokens: int | None = None, json_mode: bool = False, response_schema: dict[str, object] | None = None) -> dict[str, str]:
    clean_message = message.strip()
    if not clean_message:
        raise ValueError("Message must not be empty")
    default_system_prompt = (
        "أنت SAFWAT AI، مساعد عربي محلي. أجب عن السؤال مباشرة وباختصار شديد. "
        "لا تذكر Google أو Bing أو الإنترنت ولا تدّع الاتصال بخدمات خارجية. "
        "لا تدّع تنفيذ إجراء أو قراءة ملف إلا بعد تأكيد أداة مسجلة. "
        "لا تطلب كلمات المرور أو الأسرار ولا تعرضها. إذا لم تعرف الإجابة فقل ذلك بوضوح."
    )
    messages: list[dict[str, str]] = [{
        "role": "system", "content": (system_prompt or default_system_prompt)[:12000],
    }]
    for item in (history or [])[-8:]:
        role = item.get("role")
        content = item.get("content", "")
        if role in {"user", "assistant"} and isinstance(content, str) and content.strip():
            messages.append({"role": role, "content": content[:6000]})
    messages.append({"role": "user", "content": clean_message[:6000]})
    request_body = {
        "model": _model_name(),
        "messages": messages,
        "temperature": 0.15,
        "max_tokens": max(64, min(int(max_tokens), 4096)) if max_tokens is not None else (128 if system_prompt else 64),
        "repeat_penalty": 1.2,
        "repeat_last_n": 64,
        "stream": False,
    }
    if response_schema is not None:
        if not isinstance(response_schema, dict) or response_schema.get("type") != "object":
            raise ValueError("Response schema must be a JSON object schema")
        request_body["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "safwat_response",
                "strict": True,
                "schema": response_schema,
            },
        }
    elif json_mode:
        request_body["response_format"] = {"type": "json_object"}
    body = json.dumps(request_body).encode()
    request = Request(
        _base_url() + "/chat/completions",
        data=body,
        headers={**_auth_headers(), "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=120) as response:
            payload = json.loads(response.read())
        answer = payload["choices"][0]["message"]["content"]
        if not isinstance(answer, str) or not answer.strip():
            raise ModelUnavailable("Local model returned an empty response")
        return {"answer": answer.strip(), "model": _model_name(), "provider": "llama.cpp"}
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise ModelUnavailable("Local AI model is unavailable or returned an invalid response") from exc


def start_model() -> dict[str, object]:
    current = model_status()
    if current["available"]:
        return {"started": False, "available": True, "message": "Local model is already running"}
    try:
        existing = subprocess.run(
            ["pgrep", "-f", "llama-server.*safwat-arabic-local"],
            capture_output=True, text=True, timeout=2, check=False,
        )
        if existing.stdout.strip():
            pid = existing.stdout.strip().splitlines()[0]
            return {"started": False, "available": False, "starting": True,
                    "pid": int(pid), "message": "Local model server is already starting"}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        pass
    script = Path.home() / "SAFWAT-AI" / "start-model.sh"
    model = Path.home() / "SAFWAT-AI" / "models" / "RightNow-Arabic-0.5B-Turbo-q4_k_m.gguf"
    if (not script.is_file() or not model.is_file() or model.stat().st_size < 400_000_000
            or model.with_name(model.name + ".aria2").exists()):
        return {"started": False, "available": False, "message": "Local model file is not ready"}
    try:
        available_kb = next(
            int(line.split()[1]) for line in Path("/proc/meminfo").read_text().splitlines()
            if line.startswith("MemAvailable:")
        )
        if available_kb < 1_200_000:
            return {"started": False, "available": False,
                    "message": "Not enough free memory to safely start the local model"}
    except (OSError, StopIteration, ValueError, IndexError):
        pass
    log_path = Path.home() / "SAFWAT-AI" / "model-server.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with log_path.open("ab") as log_file:
            process = subprocess.Popen(
                [str(script)], cwd=str(Path.home() / "SAFWAT-AI"),
                stdin=subprocess.DEVNULL, stdout=log_file, stderr=subprocess.STDOUT,
                start_new_session=True, close_fds=True,
            )
    except OSError as exc:
        raise ModelUnavailable("Could not start local model server") from exc
    return {"started": True, "available": False, "starting": True, "pid": process.pid, "log": str(log_path)}


def stop_model() -> dict[str, object]:
    script = Path.home() / "SAFWAT-AI" / "stop-model.sh"
    if not script.is_file():
        return {"stopped": False, "message": "Model stop script is missing"}
    try:
        result = subprocess.run([str(script)], capture_output=True, text=True, timeout=8, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ModelUnavailable("Could not stop local model server") from exc
    output = result.stdout.strip() or result.stderr.strip() or "Stop requested"
    return {"stopped": "MODEL_SERVER_STOP_REQUESTED" in output, "message": output}
