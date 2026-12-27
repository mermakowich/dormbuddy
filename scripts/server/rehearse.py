#!/usr/bin/env python3
"""Verify two private installations and record measurements without credentials."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
import http.client
from http.cookies import SimpleCookie
import json
import math
import os
from pathlib import Path
import pty
import select
import shutil
import socket
import ssl
import subprocess
import time
from threading import Barrier, BrokenBarrierError
from urllib.parse import urlencode, urljoin

from serverctl import (
    Installation, docker_text, fresh_secret, initialize, read_release, read_settings, run,
)

SEED_METRICS = """
import json, pathlib, subprocess, sys
status = subprocess.call(["python", "-m", "dormbuddy.seed"], stdout=subprocess.DEVNULL)
group = pathlib.Path("/sys/fs/cgroup")
cpu = dict(line.split() for line in (group / "cpu.stat").read_text().splitlines())
print(json.dumps({"peak_bytes": int((group / "memory.peak").read_text()), "cpu_usec": int(cpu["usage_usec"])}))
sys.exit(status)
"""
SERVICE_NAMES = ("web", "db", "buddy", "caddy")
DORM_BLUEPRINT = {
    "participants": 1000, "rent": 500, "dorm": 500,
    "listings": 100, "swipes": 1, "favorites": 5, "matches": 0,
}


class Document(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.fields = {}
        self.links = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == "input":
            fields = dict(attrs)
            if "name" in fields and "value" in fields:
                self.fields[fields["name"]] = fields["value"]
        elif tag in {"a", "link"}:
            self.links.append(dict(attrs))


class Browser:
    def __init__(self, installation, context):
        self.host = installation.settings["PUBLIC_HOST"]
        self.port = int(installation.settings["HTTPS_PORT"])
        self.origin = f"https://{self.host}:{self.port}"
        self.connection = http.client.HTTPSConnection(self.host, self.port, context=context, timeout=9)
        self.connection._create_connection = lambda _, *args: socket.create_connection(("127.0.0.1", self.port), *args)
        self.cookie = None

    def request(self, method, path, *, status=None, data=None, headers=None):
        # A proxy restart invalidates its persistent TLS connections. Each health
        # probe needs its own connection, including retries after a broken socket.
        if path in {"/health/live", "/health/ready"}:
            self.connection.close()
        headers = dict(headers or {})
        if self.cookie:
            headers["Cookie"] = self.cookie
        body = None
        if data is not None:
            headers.setdefault("Origin", self.origin)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            body = urlencode(data).encode()
        self.connection.request(method, path, body=body, headers=headers)
        response = self.connection.getresponse()
        payload = response.read()
        if response.getheader("Set-Cookie"):
            cookie = SimpleCookie()
            cookie.load(response.getheader("Set-Cookie"))
            stored = cookie.get("__Host-dormbuddy")
            if stored:
                self.cookie = f"__Host-dormbuddy={stored.value}" if stored.value != "null" else None
        if status is not None and response.status != status:
            raise AssertionError(f"{method} {path}: expected HTTP {status}, got {response.status}")
        return response, payload

    def get(self, path, status=200):
        return self.request("GET", path, status=status)[1].decode()

    def post(self, path, from_page, *, status=303, **fields):
        form = Document(self.get(from_page)).fields
        assert form.get("csrf"), f"Missing CSRF input at {from_page}"
        return self.request("POST", path, status=status, data={"csrf": form["csrf"], **fields})[0]

    def close(self):
        self.connection.close()


def context_for(installation, path):
    pem = installation.invoke(
        "exec", "-T", "caddy", "cat", "/data/caddy/pki/authorities/local/root.crt", capture=True,
    ).stdout
    path.write_bytes(pem)
    return ssl.create_default_context(cafile=str(path))


def pause_until(condition, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if condition():
                return
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(0.25)
    raise AssertionError("Service did not reach the expected state in time.")


def timed(action):
    start = time.monotonic()
    value = action()
    return round(time.monotonic() - start, 3), value


def db_up(installation):
    installation.invoke("up", "-d", "--wait", "--wait-timeout", "65", "db", mutate=True)


def migrate(installation):
    installation.invoke("run", "--rm", "--no-deps", "-T", "bootstrap", "alembic", "upgrade", "head", mutate=True)


def seed(installation):
    result = installation.invoke(
        "run", "--rm", "--no-deps", "-T", "bootstrap", "python", "-c", SEED_METRICS, mutate=True, capture=True,
    )
    return json.loads(result.stdout)


def up(installation):
    installation.check_schema()
    installation.invoke("up", "-d", "--wait", "--wait-timeout", "100", *SERVICE_NAMES, mutate=True)


def counts(installation):
    parts = installation.sql(
        "SELECT (SELECT count(*) FROM users WHERE is_seed), "
        "(SELECT count(*) FROM profiles JOIN users ON user_id = users.id WHERE is_seed AND mode='rent'), "
        "(SELECT count(*) FROM profiles JOIN users ON user_id = users.id WHERE is_seed AND mode='dorm'), "
        "(SELECT count(*) FROM housing_listings), (SELECT count(*) FROM swipes), "
        "(SELECT count(*) FROM favorites), (SELECT count(*) FROM matches)"
    )
    return dict(zip(DORM_BLUEPRINT, map(int, parts.split("|")), strict=True))


def issue(installation, account, password):
    installation.owns_resources()
    master, slave = pty.openpty()
    child = subprocess.Popen(
        (*installation.prefix, "exec", "web", "python", "-m", "dormbuddy.seed", "--issue", account),
        env=installation.env, stdin=slave, stdout=slave, stderr=slave,
    )
    os.close(slave)
    transcript = bytearray()
    sent = False
    try:
        until = time.monotonic() + 20
        while time.monotonic() < until and child.poll() is None:
            if not select.select([master], [], [], 0.25)[0]:
                continue
            try:
                transcript.extend(os.read(master, 4096))
            except OSError:
                break
            if not sent and "Новый случайный пароль".encode() in transcript:
                os.write(master, (password + "\n").encode())
                sent = True
        assert sent and child.wait(timeout=3) == 0, "Issuing access via owner TTY failed."
        assert password.encode() not in transcript, "TTY echoed a credential."
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
        os.close(master)


def check_unsafe_settings(installation):
    overrides = ("ADMIN_GATE=admin", "COOKIE_SECURE=false", "DORMBUDDY_DEMO_PASSWORD=demo-control")
    for override in overrides:
        installation.owns_resources()
        result = subprocess.run(
            (*installation.prefix, "run", "--rm", "--no-deps", "-T", "-e", override, "bootstrap",
             "python", "-c", "from dormbuddy.config import get_settings; get_settings()"),
            env=installation.env, capture_output=True,
        )
        assert result.returncode and b"ValidationError" in result.stderr, "Unsafe setup accepted"
    return len(overrides)


def boundary_check(installation, browser):
    config = installation.settings
    port = int(config["HTTP_PORT"])
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        connection.request("GET", "/about", headers={"Host": f'{browser.host}:{port}'})
        response = connection.getresponse()
        assert response.status == 308 and response.getheader("Location") == browser.origin + "/about"
    finally:
        connection.close()
    response, _ = browser.request("GET", "/", status=200)
    assert response.getheader("Strict-Transport-Security")
    assert response.getheader("Cache-Control") == "no-store"
    cookie = response.getheader("Set-Cookie") or ""
    assert all(part in cookie.casefold() for part in ("__host-dormbuddy", "secure", "httponly", "samesite=lax", "path=/"))
    assert "domain=" not in cookie.casefold()
    browser.request("POST", "/try", status=403, data={"csrf": "invalid", "mode": "rent"})
    browser.request("POST", "/try", status=413, data={"mode": "x" * 32769})
    csrf = Document(browser.get("/")).fields["csrf"]
    browser.request("POST", "/try", status=403, headers={"Origin": "https://wrong.test"}, data={"csrf": csrf})
    assert browser.request("GET", "/", headers={"Host": "wrong.test"})[0].status >= 400
    assert browser.request("GET", "/static/media/flat-001-thumb.webp", status=200)[0].getheader(
        "Cache-Control"
    ) == "public, max-age=86400"
    service_ids = docker_text(
        "ps", "-q", "--filter", f"label=com.docker.compose.project={installation.project}",
    ).splitlines()
    services = json.loads(docker_text("inspect", *service_ids))
    assert set(SERVICE_NAMES) == {s["Config"]["Labels"]["com.docker.compose.service"] for s in services}
    for service in services:
        name = service["Config"]["Labels"]["com.docker.compose.service"]
        config = service["HostConfig"]
        expected = {
            "80/tcp": [{"HostIp": "127.0.0.1", "HostPort": installation.settings["HTTP_PORT"]}],
            "443/tcp": [{"HostIp": "127.0.0.1", "HostPort": installation.settings["HTTPS_PORT"]}],
        }
        assert (config["PortBindings"] or {}) == (expected if name == "caddy" else {})
        assert config["Memory"] > 0 and config["NanoCpus"] > 0
        assert config["RestartPolicy"]["Name"] == "unless-stopped"
        assert not any(mount.get("Source", "").endswith("docker.sock") for mount in service["Mounts"])
    # Normal direct HTTP requests on the service network must fail closed.
    code = (
        "import http.client, os; c=http.client.HTTPConnection('web',8000,timeout=3); "
        "c.request('GET','/',headers={'Host':os.environ['CHECK_HOST']}); print(c.getresponse().status)"
    )
    assert installation.invoke("exec", "-T", "-e", f"CHECK_HOST={browser.host}", "buddy", "python", "-c", code, capture=True).stdout.strip() == b"403"
    browser.request("GET", "/", status=200, headers={"X-Forwarded-Proto": "http", "X-Real-IP": "malformed"})
    return {"http_redirect": 308, "allowed_tls": True, "internal_ports_closed": True, "cookie_security": True,
            "body_limit": 413, "csrf": 403, "proxy_overwrites": True, "direct_web": 403}


def attribution_check(browser):
    path = "/static/media/attribution.html"
    for page in ("/", "/about"):
        assert any(link.get("href") == path for link in Document(browser.get(page)).links)
    html, payload = browser.request("GET", path, status=200)
    assert html.getheader("Content-Type").startswith("text/html")
    assert "default-src 'self'" in html.getheader("Content-Security-Policy")
    document = payload.decode()
    assert "Авторы изображений DormBuddy" in document and "flat-001" in document
    assert "<style" not in document.casefold()
    hrefs = [link["href"] for link in Document(document).links if link.get("rel") == "stylesheet"]
    assert [urljoin(path, href) for href in hrefs] == ["/static/credits.css"]
    css, body = browser.request("GET", "/static/credits.css", status=200)
    assert css.getheader("Content-Type").startswith("text/css")
    assert body.strip()
    return {"attribution_html": html.status, "credits_css": css.status, "stylesheet_allowed_by_csp": True}


def guests(installation, context):
    rent, dorm = [Browser(installation, context) for _ in range(2)]
    try:
        rent.post("/try", "/", mode="rent")
        dorm.post("/try", "/", mode="dorm")
        assert rent.cookie != dorm.cookie
        assert "id=\"outcome\"" not in dorm.get("/try")
        rent.post("/try/action", "/try", action="like")
        rent.post("/try/action", "/try", action="add", listing_id=1)
        assert '<a href="#flat-1">' in rent.get("/try")
        assert "id=\"outcome\"" not in dorm.get("/try")
        assert "Видимость выключена" in dorm.get("/try")
        dorm.post("/try/action", "/try", action="consent", consent="yes")
        assert "В примере видимость включена" in dorm.get("/try")
        dorm.post("/try/action", "/try", action="consent")
        assert "Видимость выключена" in dorm.get("/try")
        dorm.post("/try/action", "/try", action="like")
        assert "У вас взаимная симпатия!" in dorm.get("/try")
        assert counts(installation) == DORM_BLUEPRINT
        assert installation.sql("SELECT count(*) FROM web_sessions WHERE guest_data IS NOT NULL AND "
                                "expires_at <= created_at + interval '31 minutes'") == "2"
    finally:
        rent.close()
        dorm.close()


def percentile(numbers, fraction):
    ordered = sorted(numbers)
    return round(ordered[math.ceil(len(ordered) * fraction) - 1], 2)


def resource_snapshot(installation):
    monitor_code = (
        "cat /sys/fs/cgroup/memory.current /sys/fs/cgroup/memory.peak; "
        "awk '/^usage_usec / {print $2}' /sys/fs/cgroup/cpu.stat; cut -d' ' -f1 /proc/uptime"
    )
    def service_data(service):
        data = installation.invoke("exec", "-T", service, "sh", "-ec", monitor_code, capture=True)
        current, peak, cpu, uptime = data.stdout.split()
        return service, (int(current), int(peak), int(cpu), float(uptime))
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(service_data, SERVICE_NAMES))


def wave(installation, context, concurrency, signin=None):
    before = resource_snapshot(installation)
    start = time.monotonic()
    login_start = Barrier(concurrency, timeout=10) if signin else None

    def visitor(_):
        browser = Browser(installation, context)
        measurements = []
        errors = 0
        try:
            if signin:
                token = Document(browser.get("/login")).fields["csrf"]
                login_start.wait()
            else:
                browser.post("/try", "/", mode="rent")
            for _ in range(1 if signin else 5):
                if signin:
                    operations = [("POST", "/login", 303, {"csrf": token, "email": signin[0], "password": signin[1]})]
                else:
                    operations = [("GET", "/", 200, None), ("GET", "/try", 200, None),
                                  ("GET", "/static/media/flat-001-thumb.webp", 200, None)]
                for method, route, expected, data in operations:
                    since = time.perf_counter()
                    response, _ = browser.request(method, route, data=data)
                    measurements.append((time.perf_counter() - since) * 1000)
                    errors += response.status != expected
        except (OSError, http.client.HTTPException, AssertionError, KeyError, BrokenBarrierError):
            errors += 1
        finally:
            browser.close()
        return measurements, errors

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        workers = list(pool.map(visitor, range(concurrency)))
    seconds = time.monotonic() - start
    after = resource_snapshot(installation)
    latencies = [ms for durations, _ in workers for ms in durations]
    errors = sum(errors for _, errors in workers)
    return {
        "concurrency": concurrency, "requests": len(latencies), "errors": errors,
        "duration_s": round(seconds, 3), "p50_ms": percentile(latencies, 0.5) if latencies else None,
        "p95_ms": percentile(latencies, 0.95) if latencies else None,
        "services": {
            service: {
                "current_bytes_after": current, "cumulative_peak_bytes": peak,
                "mean_cpu_pct_one_core": round((cpu - before[service][2]) / ((uptime - before[service][3]) * 10_000), 2),
            }
            for service, (current, peak, cpu, uptime) in after.items()
        },
    }


def crash_recovery(installation, browser):
    container = docker_text(
        "ps", "-q", "--filter", f"label=com.docker.compose.project={installation.project}",
        "--filter", "label=com.docker.compose.service=web",
    )
    before = int(docker_text("inspect", container, "--format", "{{.RestartCount}}"))
    start = time.monotonic()
    installation.invoke(
        "exec", "-T", "web", "python", "-c",
        "import os, signal; from pathlib import Path; pid = Path('/proc/1/task/1/children').read_text().split()[0]; "
        "assert b'uvicorn' in Path('/proc', pid, 'cmdline').read_bytes(); os.kill(int(pid), signal.SIGKILL)",
        mutate=True, accepted=(0, 137),
    )
    pause_until(lambda: int(docker_text("inspect", container, "--format", "{{.RestartCount}}")) > before)
    pause_until(lambda: browser.request("GET", "/health/ready")[0].status == 200)
    return {"web_crash_recovery_s": round(time.monotonic() - start, 3), "daemon_restart_count_increased": True}


def exercise(installation, context, output, report):
    guests(installation, context)
    browser = Browser(installation, context)
    outsiders = Browser(installation, context)
    demo_accounts = [(f"{name}@example.com", fresh_secret()) for name in ("mila", "nadya")]
    fresh = ("rehearsal@example.org", fresh_secret())
    cfg = installation.settings
    try:
        report["boundary"] = boundary_check(installation, outsiders)
        report["static_attribution"] = attribution_check(outsiders)
        for path in ("/neighbors", "/housing", "/profile", "/buddy", "/admin"):
            outsiders.request("GET", path, status=303)
        response = browser.post("/register", "/register", email=fresh[0], password=fresh[1])
        assert response.getheader("Location") == "/profile"
        assert Document(browser.get("/profile")).fields.get("csrf")
        browser.request("GET", "/admin", status=403)
        outsiders.post("/login", "/login", status=401, email="test", password="test")
        outsiders.post("/login", "/login", status=401, email="test@example.com", password="test")
        outsiders.post("/login", "/login", status=401, email=demo_accounts[0][0], password="test")
        outsiders.post("/login", "/login", status=401, email="admin", password=cfg["ADMIN_PASSWORD"], gate=cfg["ADMIN_GATE"])
        outsiders.post("/admin/login", "/admin/login", status=401, email="admin", password="admin", gate="admin")
        outsiders.post("/admin/login", "/admin/login", status=401, email="admin", password=cfg["ADMIN_PASSWORD"])
        outsiders.post("/admin/login", "/admin/login", email="admin", password=cfg["ADMIN_PASSWORD"], gate=cfg["ADMIN_GATE"])
        outsiders.get("/admin")
        for email, password in demo_accounts:
            issue(installation, email, password)
            separate_browser = Browser(installation, context)
            try:
                response = separate_browser.post("/login", "/login", email=email, password=password)
                assert response.getheader("Location") == "/neighbors"
                separate_browser.get("/neighbors")
            finally:
                separate_browser.close()
        assert installation.sql("SELECT count(*) FROM users WHERE is_seed AND password_expires_at > now() "
                                "AND password_expires_at <= now() + interval '1 hour'") == "2"
        report["authorization"] = {"registered": 1, "temporary_seed_logins": 2, "admin_dedicated_login": True,
                                   "test_blocked_by_alias_and_email": True, "admin_needs_gate": True}
        args = Document(browser.get("/buddy")).fields
        canary = "Сосед и бюджет " + fresh_secret()
        browser.request("POST", "/buddy", status=303, data={
            "csrf": args["csrf"], "request_id": args["request_id"], "question": canary,
        })
        assert 'class="bubble buddy-bubble"' in browser.get("/buddy")
        installation.invoke("stop", "buddy", mutate=True)
        args = Document(browser.get("/buddy")).fields
        browser.request("POST", "/buddy", status=303, data={
            "csrf": args["csrf"], "request_id": args["request_id"], "question": "Можно повторить?",
        })
        assert "Повторить вопрос" in browser.get("/buddy")
        browser.request("GET", "/health/ready", status=200)
        installation.invoke("start", "buddy", mutate=True)
        pause_until(lambda: installation.invoke(
            "exec", "-T", "web", "python", "-c",
            "import urllib.request; print(urllib.request.urlopen('http://buddy:8081/health',timeout=4).status)",
            capture=True, accepted=(0, 1),
        ).stdout.strip() == b"200", seconds=35)
        installation.invoke("stop", "db", mutate=True)
        try:
            browser.request("GET", "/health/live", status=200)
            browser.request("GET", "/health/ready", status=503)
        finally:
            installation.invoke("start", "db", mutate=True)
        pause_until(lambda: browser.request("GET", "/health/ready")[0].status == 200)
        install_revision = installation.sql("SELECT version_num FROM alembic_version")
        report["restart_readiness_s"] = {}
        for service in SERVICE_NAMES:
            def restart():
                installation.invoke("restart", service, mutate=True)
                pause_until(lambda: browser.request("GET", "/health/ready")[0].status == 200)
            wall, _ = timed(restart)
            report["restart_readiness_s"][service] = wall
        _, _ = timed(lambda: migrate(installation))
        report["repeat_seed"] = dict(zip(("seconds", "resources"), timed(lambda: seed(installation)), strict=True))
        assert installation.sql("SELECT count(*) FROM users WHERE NOT is_seed") == "1"
        assert installation.sql("SELECT count(*) FROM buddy_messages") == "2"
        assert counts(installation) == DORM_BLUEPRINT
        report["dependencies"] = {"buddy_failure_preserved_question": True, "db_loss_readiness": 503,
                                  "db_loss_liveness": 200, "revision": install_revision}
        report["visitors"] = [wave(installation, context, count) for count in (1, 5, 10)]
        report["login_burst"] = wave(installation, context, 10, signin=fresh)
        assert all(wave["errors"] == 0 for wave in report["visitors"] + [report["login_burst"]])
        throttle = Browser(installation, context)
        try:
            token = Document(throttle.get("/login")).fields["csrf"]
            for attempt in range(13):
                throttle.request("POST", "/login", status=401 if attempt < 12 else 429, data={
                    "csrf": token, "email": "rate-check@example.org", "password": fresh[1],
                })
        finally:
            throttle.close()
        report["authorization"]["identity_attempt_13"] = 429
        report["web_crash_recovery"] = crash_recovery(installation, browser)
        logs = installation.invoke("logs", "--no-color", capture=True).stdout
        for value in [*(cfg[k] for k in ("ADMIN_PASSWORD", "ADMIN_GATE", "POSTGRES_PASSWORD", "SESSION_SECRET")),
                      fresh[1], *(password for _, password in demo_accounts), canary]:
            assert value.encode() not in logs, "Private value appeared in a service log."
        report["private_log_scan"] = "pass"
        report["storage"] = {
            "db_bytes": int(installation.sql("SELECT pg_database_size(current_database())")),
            "host_free_bytes": shutil.disk_usage(output).free,
            "volume_bytes_approx": int(installation.invoke(
                "exec", "-T", "db", "sh", "-c", 'du -sk "$PGDATA" | cut -f1', capture=True,
            ).stdout.strip()) * 1024,
        }
        installation.backup(output / "restore.dump")
        report["storage"]["backup_bytes"] = (output / "restore.dump").stat().st_size
        return fresh
    finally:
        browser.close()
        outsiders.close()


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--project", required=True)
    parser.add_argument("--edge", required=True)
    parser.add_argument("--backend", required=True)
    parser.add_argument("--http", required=True, type=int)
    parser.add_argument("--https", required=True, type=int)
    parser.add_argument("--restore-edge", required=True)
    parser.add_argument("--restore-backend", required=True)
    parser.add_argument("--restore-http", required=True, type=int)
    parser.add_argument("--restore-https", required=True, type=int)
    args = parser.parse_args()
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    release = read_release(args.release)
    report = {"release": release, "external_access": False, "result": "failed"}
    host_info = docker_text("info", "--format", "{{.Architecture}}|{{.NCPU}}|{{.MemTotal}}")
    report["daemon_architecture"], cores, memory = host_info.split("|")
    report["daemon_cores"], report["daemon_memory_bytes"] = int(cores), int(memory)
    report["cold_start_s"] = {}
    installations = []
    step = "init"
    try:
        for index, key in enumerate(("primary", "restore")):
            private = args.output / f"{key}.env"
            primary = index == 0
            values = argparse.Namespace(
                env=private, restore_from_settings=None if primary else args.output / "primary.env",
                choose_owner_secrets=False, domain="portal.test" if primary else "restored.test",
                tls="internal", bind="127.0.0.1", http=args.http if primary else args.restore_http,
                https=args.https if primary else args.restore_https, edge=args.edge if primary else args.restore_edge,
                backend=args.backend if primary else args.restore_backend,
            )
            initialize(values)
            name = args.project if primary else f"{args.project}-r"
            installation = Installation(name, read_settings(private), release)
            installations.append(installation)
            stage = report["cold_start_s"] if primary else report.setdefault("restore_s", {})
            step = f"{key}: database ready"
            stage["db_ready"], _ = timed(lambda: db_up(installation))
            if primary:
                step = "migrations"
                stage["migrations"], _ = timed(lambda: migrate(installation))
                step = "first seed"
                stage["seed"], report["seed_resources"] = timed(lambda: seed(installation))
                report["initial_counts"] = counts(installation)
                assert report["initial_counts"] == DORM_BLUEPRINT
                step = "fail closed with unsafe server settings"
                report["refused_settings"] = check_unsafe_settings(installation)
            else:
                step = "restore dump"
                stage["restore_dump"], _ = timed(lambda: installation.restore(args.output / "restore.dump"))
                assert installation.sql("SELECT version_num FROM alembic_version") == report["dependencies"]["revision"]
                assert counts(installation) == DORM_BLUEPRINT
            step = f"{key}: web readiness"
            stage["web_ready"], _ = timed(lambda: up(installation))
            ca = args.output / f"{key}-ca.pem"
            context = context_for(installation, ca)
            browser = Browser(installation, context)
            wall, _ = timed(lambda: pause_until(lambda: browser.request("GET", "/health/ready")[0].status == 200))
            stage["verified_https"], stage["total"] = wall, round(sum(stage.values()) + wall, 3)
            browser.close()
            if primary:
                step = "HTTP/2"
                protocol = run((
                    "curl", "--noproxy", "*", "--silent", "--show-error", "--fail", "--http2", "--cacert", ca,
                    "--resolve", f"{browser.host}:{browser.port}:127.0.0.1",
                    "--output", os.devnull, "--write-out", "%{http_version}", f"{browser.origin}/health/ready",
                ), capture_output=True, text=True).stdout
                assert protocol.strip() == "2"
                report["https_protocol"] = "h2"
                step = "main scenarios and measurements"
                account = exercise(installation, context, args.output, report)
            else:
                step = "restored login and records"
                browser = Browser(installation, context)
                try:
                    browser.post("/login", "/login", email=account[0], password=account[1])
                    assert 'class="bubble buddy-bubble"' in browser.get("/buddy")
                    assert installation.sql("SELECT count(*) FROM buddy_messages") == "2"
                    assert installation.sql("SELECT count(*) FROM users WHERE NOT is_seed") == "1"
                finally:
                    browser.close()
                report["restore_verified"] = True
        report["result"] = "passed"
    finally:
        report["last_step"] = step
        for installation in reversed(installations):
            try:
                installation.invoke("stop", "caddy", "web", "buddy", "db", mutate=True)
            except SystemExit:
                report["stop_error"] = True
        (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
        print(f"Rehearsal {report['result']}: {step}.")


if __name__ == "__main__":
    cli()
