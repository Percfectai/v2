import llm_client


class _Resp:
    def __init__(self, status=200, payload=None):
        self.status_code = status
        self._payload = payload or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


def _ok(text="{\"description\": \"hi\", \"tags\": []}"):
    return _Resp(200, {"choices": [{"message": {"content": text}}]})


def test_disabled_without_flag(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_test")
    monkeypatch.delenv("LLM_PRIMARY", raising=False)
    called = []
    monkeypatch.setattr(llm_client.requests, "post", lambda *a, **k: called.append(1) or _ok())
    assert llm_client.pollinations_text("s", "u") is None
    assert called == []


def test_disabled_without_key(monkeypatch):
    monkeypatch.delenv("POLLINATIONS_API_KEY", raising=False)
    monkeypatch.setenv("LLM_PRIMARY", "pollinations")
    assert llm_client.pollinations_text("s", "u") is None


def test_success_sends_openai_shape(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_test")
    monkeypatch.setenv("LLM_PRIMARY", "pollinations")
    monkeypatch.delenv("POLLINATIONS_TEXT_MODEL", raising=False)
    seen = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        seen.update(url=url, headers=headers, body=json)
        return _ok()

    monkeypatch.setattr(llm_client.requests, "post", fake_post)
    out = llm_client.pollinations_text("sys", "user msg", json_mode=True, max_tokens=50)
    assert out.startswith("{")
    assert seen["url"] == "https://gen.pollinations.ai/v1/chat/completions"
    assert seen["headers"]["Authorization"] == "Bearer sk_test"
    assert seen["body"]["model"] == llm_client.DEFAULT_TEXT_MODEL
    assert seen["body"]["response_format"] == {"type": "json_object"}
    assert seen["body"]["messages"][0] == {"role": "system", "content": "sys"}
    assert seen["body"]["messages"][1] == {"role": "user", "content": "user msg"}


def test_http_error_returns_none(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_test")
    monkeypatch.setenv("LLM_PRIMARY", "pollinations")
    monkeypatch.setattr(llm_client.requests, "post", lambda *a, **k: _Resp(402))
    assert llm_client.pollinations_text("s", "u") is None


def test_empty_reply_returns_none(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_test")
    monkeypatch.setenv("LLM_PRIMARY", "pollinations")
    monkeypatch.setattr(llm_client.requests, "post", lambda *a, **k: _ok("   "))
    assert llm_client.pollinations_text("s", "u") is None
