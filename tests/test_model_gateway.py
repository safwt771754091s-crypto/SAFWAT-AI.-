import json

from backend.app import model_gateway


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


def test_model_status_reports_local_server(monkeypatch):
    monkeypatch.setattr(model_gateway, "urlopen", lambda *_args, **_kwargs: FakeResponse({
        "data": [{"id": "safwat-arabic-local"}]
    }))
    result = model_gateway.model_status()
    assert result["available"] is True
    assert result["provider"] == "llama.cpp"
    assert result["loaded_models"] == ["safwat-arabic-local"]


def test_chat_sends_only_user_and_assistant_history(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["body"] = json.loads(request.data)
        captured["timeout"] = timeout
        return FakeResponse({"choices": [{"message": {"content": "مرحباً"}}]})

    monkeypatch.setattr(model_gateway, "urlopen", fake_urlopen)
    result = model_gateway.chat("اختبر", [
        {"role": "system", "content": "لا تمرر هذا الدور"},
        {"role": "user", "content": "سابق"},
        {"role": "assistant", "content": "رد سابق"},
    ])
    assert result["answer"] == "مرحباً"
    assert [item["role"] for item in captured["body"]["messages"]] == [
        "system", "user", "assistant", "user"
    ]
    assert captured["timeout"] == 120


def test_chat_rejects_blank_message():
    try:
        model_gateway.chat("   ")
    except ValueError as exc:
        assert "empty" in str(exc).lower()
    else:
        raise AssertionError("Blank messages must be rejected")


def test_chat_can_request_json_object_mode(monkeypatch):
    captured = {}
    def fake_urlopen(request, timeout):
        captured["body"] = json.loads(request.data)
        return FakeResponse({"choices": [{"message": {"content": '{"ok":true}'}}]})
    monkeypatch.setattr(model_gateway, "urlopen", fake_urlopen)
    result = model_gateway.chat("return JSON", system_prompt="JSON only",
                                max_tokens=512, json_mode=True)
    assert result["answer"] == '{"ok":true}'
    assert captured["body"]["response_format"] == {"type": "json_object"}
    assert captured["body"]["max_tokens"] == 512
