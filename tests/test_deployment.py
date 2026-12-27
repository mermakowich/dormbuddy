"""Проверки состава серверной сборки и границ локальной установки."""

import json
import stat
import subprocess
import sys

import pytest

from scripts.server import build


def test_snapshot_contains_public_attribution_and_assets(tmp_path):
    digest, count = build.source_digest(tmp_path)
    assert (digest, count) == build.source_digest()
    page = tmp_path / "dormbuddy/static/media/attribution.html"
    css = tmp_path / "dormbuddy/static/credits.css"
    assert "Авторы изображений DormBuddy" in page.read_text(encoding="utf-8")
    assert css.stat().st_size
    manifest = json.loads((tmp_path / "dormbuddy/static/media/manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["listings"]) == 100
    assert not list(tmp_path.rglob(".env*"))


@pytest.mark.parametrize(("asset", "exists"), [("missing.css", False), ("unsupported.avif", True)])
def test_context_rejects_missing_or_excluded_static_reference(tmp_path, monkeypatch, asset, exists):
    static = tmp_path / "dormbuddy/static"
    static.mkdir(parents=True)
    (static / "entry.js").write_text(f'const path = "/static/{asset}?version=2";')
    if exists:
        (static / asset).touch()
    monkeypatch.setattr(build, "ROOT", tmp_path)
    monkeypatch.setattr(build, "FIXED", ())
    with pytest.raises(SystemExit, match=f"Referenced asset is missing.*{asset}"):
        build.source_digest()


def test_server_init_restricts_internal_tls_to_local_test_domain(tmp_path):
    path = tmp_path / "server.env"
    command = [
        sys.executable, str(build.ROOT / "scripts/server/serverctl.py"),
        "--env", str(path), "init", "--tls", "internal",
        "--http", "44780", "--https", "44743",
        "--edge", "10.247.91.0/28", "--backend", "10.247.91.16/28",
    ]
    for bind, domain in (("0.0.0.0", "portal.test"), ("127.0.0.1", "portal.example.org")):
        result = subprocess.run([*command, "--bind", bind, "--domain", domain], capture_output=True)
        assert result.returncode != 0 and not path.exists()
    result = subprocess.run([*command, "--bind", "127.0.0.1", "--domain", "portal.test"], capture_output=True)
    assert result.returncode == 0
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    settings = dict(line.split("=", 1) for line in path.read_text().splitlines())
    assert len({settings[name] for name in ("ADMIN_PASSWORD", "ADMIN_GATE", "POSTGRES_PASSWORD", "SESSION_SECRET")}) == 4
    for name in ("ADMIN_PASSWORD", "ADMIN_GATE", "POSTGRES_PASSWORD", "SESSION_SECRET"):
        assert settings[name].encode() not in result.stdout + result.stderr


def test_snapshot_under_restrictive_umask_keeps_host_modes_private(tmp_path):
    subprocess.run(
        [
            sys.executable, "-c",
            "from pathlib import Path; from scripts.server.build import source_digest; import sys; "
            "source_digest(Path(sys.argv[1]))",
            str(tmp_path),
        ],
        cwd=build.ROOT, umask=0o077, check=True,
    )
    for relative in (
        "alembic.ini", "scripts/buddy_mock.py", "dormbuddy/templates/base.html",
        "dormbuddy/static/media/attribution.html", "migrations/env.py",
        "deploy/Caddyfile", "deploy/tls-internal.caddy", "deploy/tls-public.caddy",
    ):
        source = tmp_path / relative
        assert stat.S_IMODE(source.stat().st_mode) == 0o600
        assert stat.S_IMODE(source.parent.stat().st_mode) == 0o700


def test_health_probe_reconnects_after_a_proxy_restart(monkeypatch):
    from http.client import RemoteDisconnected
    from types import SimpleNamespace
    from unittest.mock import Mock, call

    monkeypatch.syspath_prepend(str(build.ROOT / "scripts/server"))
    import rehearse

    connection = Mock()
    connection.getresponse.side_effect = [
        RemoteDisconnected(), SimpleNamespace(status=200, read=lambda: b"{}", getheader=lambda name: None),
    ]
    monkeypatch.setattr(rehearse.http.client, "HTTPSConnection", lambda *args, **kwargs: connection)
    instance = SimpleNamespace(settings={"PUBLIC_HOST": "portal.test", "HTTPS_PORT": "44743"})
    client = rehearse.Browser(instance, None)
    rehearse.pause_until(lambda: client.request("GET", "/health/ready")[0].status == 200, seconds=3)
    assert connection.method_calls == [
        call.close(), call.request("GET", "/health/ready", body=None, headers={}), call.getresponse(),
    ] * 2
