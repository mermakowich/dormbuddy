"""Локальный демозапуск не требует внешней модели, пароль и ключи не печатаются."""

import json
import stat

import pytest

from scripts.buddy_mock import reply
from scripts.demo import create_settings, load_settings


def test_new_demo_is_private_and_an_existing_file_survives(tmp_path, capsys):
    first, second = tmp_path / ".env.a", tmp_path / ".env.b"
    create_settings(first)
    create_settings(second)
    a, b = load_settings(first), load_settings(second)
    for field in ("SESSION_SECRET", "POSTGRES_PASSWORD", "DORMBUDDY_DEMO_PASSWORD", "COMPOSE_PROJECT_NAME"):
        assert a[field] != b[field]
    assert stat.S_IMODE(first.stat().st_mode) == 0o600
    assert a["BUDDY_API_KEY"] == ""
    with pytest.raises(FileExistsError):
        create_settings(first)
    assert a == load_settings(first)
    assert not any(capsys.readouterr())


def test_unmanaged_file_is_left_alone(tmp_path):
    path = tmp_path / ".env"
    path.write_text("DATABASE_URL=чужая-база", encoding="utf-8")
    with pytest.raises(SystemExit, match="уже существует"):
        load_settings(path)
    assert path.read_text(encoding="utf-8") == "DATABASE_URL=чужая-база"


@pytest.mark.parametrize("interactive", [False, True])
def test_sql_examples_and_defense_menu(monkeypatch, interactive):
    from scripts import demo

    calls = []

    def compose(*args, stdin=None):
        if args[0] == "ps":
            calls.append("status")
            return
        assert args[:5] == ("exec", "-T", "db", "psql", "-X")
        assert "ON_ERROR_STOP=1" in args
        assert stdin.read().rstrip().endswith(b"ROLLBACK;")
        calls.append(stdin.name)

    keys = iter(["d", "9", "0", "unknown.sql", *"12345678", "0", "q", "1"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(keys))
    demo.run_sql(compose, interactive=interactive)
    examples = sorted((demo.ROOT / "sql/demo").glob("0[1-8]_*.sql"))
    assert len(examples) == 8
    expected = [str(path) for path in examples]
    if interactive:
        docs = demo.ROOT / "docs/database"
        counts = str(docs / "COUNTS.sql")
        expected = ["status", "status", str(docs / "INSPECT.sql"), counts, *expected, counts]
    assert calls == expected


def test_demo_buddy_uses_supplied_context_and_history():
    context = {"месячная доля аренды, ₽": [23000, 32000]}
    messages = [
        {"role": "system", "content": "Помощник\nПрофиль: " + json.dumps(context)},
        {"role": "user", "content": "Что учесть при переезде?"},
        {"role": "assistant", "content": "Продумай дорогу."},
        {"role": "user", "content": "А что с бюджетом?"},
    ]
    text = reply(messages)
    assert text.startswith("В анкете твоя доля аренды")
    assert "23 000" in text and "32 000" in text
    next_question = {"role": "user", "content": "О чём договориться с соседом?"}
    assert "уже обсуждали бюджет" in reply([*messages, {"role": "assistant", "content": text}, next_question])
    assert "уже обсуждали бюджет" not in reply([messages[0], next_question])


def test_subnet_and_stand_identity_are_checked(tmp_path, monkeypatch):
    from ipaddress import ip_network
    from scripts import demo

    path = tmp_path / ".env.unit"
    demo.create_settings(path, occupied=["10.192.0.0/16", "172.20.0.0/16"])
    values = demo.load_settings(path)
    subnet = ip_network(values["DORMBUDDY_SUBNET"])
    assert subnet.prefixlen == 28 and not subnet.overlaps(ip_network("10.192.0.0/16"))
    assert values["DORMBUDDY_STAND_ID"]
    monkeypatch.setattr(demo.subprocess, "check_output", lambda *args, **kwargs: "other\n")
    with pytest.raises(SystemExit, match="занят другим стендом"):
        demo.check_ownership(values)
    path.write_text(path.read_text().replace(str(subnet), "127.0.0.0/8"))
    with pytest.raises(SystemExit, match="подсеть"):
        demo.load_settings(path)
    with pytest.raises(SystemExit, match="Нет свободной"):
        demo.free_subnet(["10.0.0.0/8"])


def test_local_ports_do_not_share_session_cookie():
    from dormbuddy.config import Settings

    def settings(port):
        return Settings(database_url="postgresql+psycopg://localhost/db", web_port=port)

    names = {settings(port).session_cookie for port in (18080, 18081)}
    assert len(names) == 2 and "dormbuddy_session" not in names and "__Host-dormbuddy" not in names


def test_ready_database_cannot_mask_unreadable_pages_or_static_files():
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    from scripts.demo import verify_pages

    pages = {
        "/health/ready": (200, "application/json", b'{"status":"ready"}'),
        "/": (200, "text/html", b'<form action="/try">'),
        "/login": (200, "text/html", b'<form action="/login">'),
        "/static/style.css": (200, "text/css", b"@font-face {}"),
        "/static/media/attribution.html": (200, "text/html", b'<link href="../credits.css">'),
    }

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            status, kind, body = pages[self.path]
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Site) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            verify_pages(server.server_port)
            for path, broken in (
                ("/", (500, "text/plain", b"TemplateNotFound")),
                ("/login", (200, "text/html", b"Missing form")),
                ("/static/style.css", (200, "text/html", b"@font-face")),
                ("/static/media/attribution.html", (404, "text/plain", b"Missing")),
            ):
                original, pages[path] = pages[path], broken
                with pytest.raises(SystemExit, match="Стенд не готов"):
                    verify_pages(server.server_port)
                pages[path] = original
        finally:
            server.shutdown()
            thread.join()
