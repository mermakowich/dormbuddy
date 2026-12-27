"""Граничные случаи веб-форм и контракта Buddy без внешней сети."""

import asyncio
from secrets import token_urlsafe

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.orm import Session

from dormbuddy import llm
from dormbuddy.config import get_settings
from dormbuddy.main import app
from dormbuddy.seed import seed


def test_invalid_record_ids_and_parser_errors_have_russian_html(postgres):
    with Session(postgres) as session:
        seed(session, token_urlsafe(24))
    client = TestClient(app)
    signup = client.get("/register")
    response = client.post("/register", follow_redirects=False, data={
        "csrf": signup.context["csrf"], "email": "forms@example.com", "password": "test-registration",
    })
    assert response.status_code == 303
    for path in ("/housing/abc", "/housing/0", "/matches/2147483648/housing"):
        error = client.get(path)
        assert error.status_code == 422 and "text/html" in error.headers["content-type"]
        assert "Проверь адрес" in error.text
    error = client.post("/profile", files={"file": ("file.txt", b"test")})
    assert error.status_code == 400 and "Проверь данные формы" in error.text


@pytest.mark.parametrize("body", [
    b"invalid json", b"{}", b'{"choices":[]}', b'{"choices":[{"message":{"content":42}}]}',
    b'{"choices":[{"message":{"content":"   "}}]}',
])
def test_buddy_rejects_malformed_response(monkeypatch, body):
    settings = get_settings().model_copy(update={
        "buddy_api_key": SecretStr("test-token"), "buddy_base_url": "https://llm.example/v1",
    })
    original = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=body))
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kwargs: original(transport=transport, **kwargs))
    with pytest.raises(llm.ProviderUnavailable):
        asyncio.run(llm.request_answer(settings, {}, [], "Как подготовиться к переезду?"))
