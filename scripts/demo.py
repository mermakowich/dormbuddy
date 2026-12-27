"""Запуск и остановка отдельных учебных стендов без удаления данных."""

import argparse
from http.client import HTTPConnection, HTTPException
import os
from ipaddress import ip_network
from pathlib import Path
import re
import secrets
from shutil import which
import socket
import subprocess

ROOT = Path(__file__).resolve().parents[1]
HEADER = "# Локальный стенд DormBuddy V2. Не публикуй этот файл."
DEMO_NAME = re.compile(r"[a-z][a-z0-9_]{0,20}")


def available_port(preferred):
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", preferred))
        except OSError:
            sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def free_subnet(occupied):
    # Явная подсеть позволяет поднимать стенды даже при полном стандартном пуле Docker.
    networks = [ip_network(item, strict=False) for item in occupied if item and ":" not in item]
    for _ in range(256):
        block = ip_network(f"10.{192 + secrets.randbelow(48)}.{secrets.randbelow(256)}.{16 * secrets.randbelow(16)}/28")
        if not any(block.overlaps(network) for network in networks):
            return str(block)
    raise SystemExit("Нет свободной подсети для стенда. Существующие сети не изменены.")


def docker_subnets():
    def output(*args):
        return subprocess.check_output(["docker", "network", *args], text=True).split()

    ids = output("ls", "-q")
    return output("inspect", "-f", "{{range .IPAM.Config}}{{.Subnet}} {{end}}", *ids) if ids else []


def create_settings(path, *, no_key=False, occupied=()):
    named = path.name != ".env"
    db_port = available_port(0 if named else 55432)
    web_port = available_port(0 if named else 18080)
    while web_port == db_port:
        web_port = available_port(0)
    password = secrets.token_urlsafe(27)
    settings = {
        "COMPOSE_PROJECT_NAME": "dormbuddy_" + secrets.token_hex(6),
        "WEB_PORT": str(web_port),
        "DORMBUDDY_SUBNET": free_subnet(occupied),
        "DORMBUDDY_STAND_ID": secrets.token_hex(16),
        "POSTGRES_PORT": str(db_port),
        "POSTGRES_PASSWORD": password,
        "DATABASE_URL": f"postgresql+psycopg://dormbuddy:{password}@127.0.0.1:{db_port}/dormbuddy",
        "SESSION_SECRET": secrets.token_urlsafe(48),
        "DORMBUDDY_DEMO_PASSWORD": secrets.token_urlsafe(15),
        "COOKIE_SECURE": "false",
        "BUDDY_BASE_URL": "http://127.0.0.1:8081/v1",
        "BUDDY_MODEL": "dormbuddy-local-demo",
        "BUDDY_API_KEY": "",
    }
    if no_key:
        settings["LOCAL_BUDDY_TOKEN"] = ""
    # Режим x запрещает перезапись. У каждого стенда отдельные проект, том и пароль.
    with open(path, "x", encoding="utf-8", opener=private_file) as file:
        print(HEADER, file=file)
        for key, value in settings.items():
            print(f"{key}={value}", file=file)


def private_file(path, flags):
    return os.open(path, flags, 0o600)


def load_settings(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != HEADER:
        raise SystemExit(f"{path.name} уже существует. Выбери другое имя стенда через --name.")
    settings = dict(line.split("=", 1) for line in lines[1:] if "=" in line and not line.startswith("#"))
    if not re.fullmatch(r"dormbuddy_[0-9a-f]{12}", settings.get("COMPOSE_PROJECT_NAME", "")):
        raise SystemExit("Не удалось определить учебный проект. Проверь файл настроек.")
    if not re.fullmatch(r"[a-f0-9]{32}", settings.get("DORMBUDDY_STAND_ID", "")):
        raise SystemExit("Нет идентификатора владельца локального стенда.")
    if not all(settings.get(key, "").isdecimal() and len(settings[key]) <= 5
               and 1024 <= int(settings[key]) <= 65535 for key in ("POSTGRES_PORT", "WEB_PORT")):
        raise SystemExit("Проверь локальные порты выбранного стенда.")
    try:
        subnet = ip_network(settings["DORMBUDDY_SUBNET"])
        if not subnet.subnet_of(ip_network("10.0.0.0/8")) or subnet.prefixlen != 28:
            raise ValueError
    except (KeyError, ValueError, TypeError):
        raise SystemExit("Проверь подсеть выбранного стенда.") from None
    return settings


def check_ownership(settings):
    project, owner = settings["COMPOSE_PROJECT_NAME"], settings["DORMBUDDY_STAND_ID"]
    label = f"label=com.docker.compose.project={project}"
    # Инспектируем только метки. При копировании старого .env нельзя захватить чужой проект.
    for resource, label_field in (("container", ".Config.Labels"), ("network", ".Labels"), ("volume", ".Labels")):
        command = ["docker", resource, "ls", "-q", "--filter", label]
        if resource == "container":
            command.append("-a")
        ids = subprocess.check_output(command, text=True).split()
        if not ids:
            continue
        template = '{{index ' + label_field + ' "org.dormbuddy.stand"}}'
        if resource == "container":
            template += '|{{index .Config.Labels "com.docker.compose.project.working_dir"}}'
        actual = subprocess.check_output(
            ["docker", resource, "inspect", "-f", template, *ids], text=True,
        ).splitlines()
        expected = f"{owner}|{ROOT}" if resource == "container" else owner
        if len(actual) != len(ids) or any(row != expected for row in actual):
            raise SystemExit("Проект занят другим стендом. Выбери новое имя и не копируй настройки.")


def local_chromium():
    for path in (which("chromium"), which("google-chrome"), which("chromium-browser"),
                 "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"):
        if path and Path(path).is_file():
            return str(path)
    return None


def verify_pages(port):
    """Проверить реальную выдачу для браузера, включая файлы за пределами Python."""
    for path, mime, marker in (
        ("/", "text/html", b'action="/try"'),
        ("/login", "text/html", b'action="/login"'),
        ("/static/style.css", "text/css", b"@font-face"),
        ("/static/media/attribution.html", "text/html", b"credits.css"),
    ):
        connection = HTTPConnection("127.0.0.1", int(port), timeout=10)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            if (response.status != 200 or response.headers.get_content_type() != mime
                    or marker not in response.read(256 * 1024)):
                raise SystemExit(f"Стенд не готов. Проверь страницу {path} (HTTP {response.status}).")
        except (HTTPException, OSError):
            raise SystemExit(f"Не удалось открыть {path} на выбранном локальном стенде.") from None
        finally:
            connection.close()


def run_sql(compose, *, interactive=False):
    scripts = sorted((ROOT / "sql/demo").glob("[0-9][0-9]_*.sql"))
    if [script.name[:2] for script in scripts] != [f"{i:02}" for i in range(1, 9)]:
        raise SystemExit("Проверь комплект из восьми SQL-сценариев в sql/demo.")

    def execute(script):
        print(f"\n{script.name}", flush=True)
        with script.open("rb") as stream:
            compose("exec", "-T", "db", "psql", "-X", "-U", "dormbuddy", "-d", "dormbuddy",
                    "-v", "ON_ERROR_STOP=1", stdin=stream)

    if not interactive:
        for script in scripts:
            execute(script)
        return

    docs = ROOT / "docs/database"
    files = {str(i): script for i, script in enumerate(scripts, start=1)}
    files.update({"9": docs / "INSPECT.sql", "0": docs / "COUNTS.sql"})

    def status():
        print("Сервис\tСостояние\tГотовность", flush=True)
        compose("ps", "--format", "{{.Service}}\t{{.State}}\t\t{{.Health}}")

    status()
    while True:
        print("\n0  Счётчики    1–8  SQL    9  Схема    d  Docker    q  Выход")
        try:
            key = input("PostgreSQL  › ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if key == "q":
            return
        if key == "d":
            status()
        elif key in files:
            execute(files[key])
        else:
            print("Введите одну цифру от 0 до 9, d или q.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=[
        "up", "stop", "status", "buddy-off", "buddy-on", "sql", "sql-menu", "test", "browser", "browser-admin",
    ])
    parser.add_argument("--name", default=None, help="Отдельный стенд, например rehearsal или defense")
    parser.add_argument("--no-key", action="store_true", help="Создать стенд с отключёнными ответами Buddy")
    args = parser.parse_args()
    if not args.name and args.action.startswith("browser"):
        parser.error("Браузер изменяет данные. Используй отдельный свежий стенд с --name.")
    if args.name is None:
        args.name = "defense"
    if not DEMO_NAME.fullmatch(args.name):
        parser.error("В имени используй строчные латинские буквы, цифры и подчёркивание.")
    path = ROOT / f".env.{args.name}"
    if args.no_key and (args.action != "up" or path.exists()):
        parser.error("--no-key доступен только при создании нового стенда.")
    if not path.exists():
        if args.action != "up":
            raise SystemExit("Стенд не создан. Сначала выполни up.")
        create_settings(path, no_key=args.no_key, occupied=docker_subnets())
    settings = load_settings(path)
    check_ownership(settings)
    # Настройки в оболочке не должны менять проект, порты или базу выбранного стенда.
    env = {key: value for key, value in os.environ.items()
           if not key.startswith("COMPOSE_") and key not in settings and key not in {
               "LOCAL_BUDDY_TOKEN", "SERVER_MODE", "ADMIN_PASSWORD", "ADMIN_GATE", "PUBLIC_HOST", "TRUSTED_PROXY",
           }}
    command = ["docker", "compose", "-f", "compose.yaml", "--env-file", path.name,
               "-p", settings["COMPOSE_PROJECT_NAME"]]

    def compose(*arguments, **kwargs):
        return subprocess.run([*command, *arguments], cwd=ROOT, env=env, check=True, **kwargs)

    if args.action in {"test", "browser", "browser-admin"}:
        # Не используем случайно унаследованный адрес БД, ключ или чужую сессию.
        expected = (f"postgresql+psycopg://dormbuddy:{settings['POSTGRES_PASSWORD']}"
                    f"@127.0.0.1:{settings['POSTGRES_PORT']}/dormbuddy")
        if settings.get("DATABASE_URL") != expected:
            raise SystemExit("Тесты требуют локальную базу выбранного стенда.")
        services = [("db", "5432", "POSTGRES_PORT")]
        if args.action.startswith("browser"):
            services.append(("web", "8000", "WEB_PORT"))
        for service, port, key in services:
            bound = compose("port", service, port, capture_output=True, text=True).stdout.strip()
            if bound != "127.0.0.1:" + settings[key]:
                raise SystemExit("Порт не принадлежит выбранному стенду. Проверь status.")
        env.update(settings)
        env["BUDDY_API_KEY"] = ""
        if args.action == "test":
            runs = [["pytest", "-q"]]
        else:
            if chromium := local_chromium():
                env.setdefault("DORMBUDDY_CHROMIUM", chromium)
            env["DORMBUDDY_BROWSER_URL"] = f"http://127.0.0.1:{settings['WEB_PORT']}"
            env["DORMBUDDY_SCREENSHOTS"] = str(ROOT / "screenshots" / args.name)
            # Проверка полного набора, действий и избранного сценарных участников в той же БД.
            fresh = compose(
                "exec", "-T", "web", "python", "-c",
                "from sqlalchemy.orm import Session; from dormbuddy.db import get_engine; "
                "from dormbuddy.seed import is_fresh; "
                "print('fresh' if is_fresh(Session(get_engine())) else 'used')",
                capture_output=True, text=True,
            ).stdout.strip()
            lock = ROOT / ".local" / ("browser-" + settings["DORMBUDDY_STAND_ID"])
            lock.parent.mkdir(exist_ok=True)
            if fresh != "fresh" or lock.exists():
                raise SystemExit("Для браузерного сценария нужен свежий стенд. Выбери новое имя при up.")
            try:
                lock.mkdir()
            except FileExistsError:
                raise SystemExit("Браузерный сценарий уже запускался.") from None
            runs = [["python", "tests/browser_coursework.py", args.name]]
            if args.action == "browser-admin":
                runs = [["python", "tests/browser_admin.py"]]
            elif settings.get("LOCAL_BUDDY_TOKEN") == "":
                runs = [["python", "tests/browser_smoke.py"], ["python", "tests/browser_qa.py"]]
        for run in runs:
            subprocess.run(["uv", "run", "--locked", *run], cwd=ROOT, env=env, check=True)
        return
    if args.action in {"sql", "sql-menu"}:
        bound = compose("port", "db", "5432", capture_output=True, text=True).stdout.strip()
        if bound != "127.0.0.1:" + settings["POSTGRES_PORT"]:
            raise SystemExit("Порт БД не принадлежит выбранному стенду. Проверь status.")
        run_sql(compose, interactive=args.action == "sql-menu")
        return
    actions = {
        "up": ["up", "-d", "--build", "--wait", "--wait-timeout", "300"],
        "stop": ["stop"],
        "status": ["ps", "-a"],
        "buddy-off": ["stop", "buddy"],
        "buddy-on": ["up", "-d", "--wait", "buddy"],
    }
    compose(*actions[args.action])
    if args.action == "up":
        bound = compose("port", "web", "8000", capture_output=True, text=True).stdout.strip()
        if bound != "127.0.0.1:" + settings["WEB_PORT"]:
            raise SystemExit("Порт не принадлежит выбранному стенду. Проверь status.")
        verify_pages(settings["WEB_PORT"])
    if args.action in {"up", "status"}:
        print(f"Адрес стенда — http://127.0.0.1:{settings['WEB_PORT']}/")
        print(f"Пароль учебных аккаунтов находится в {path.name}, поле DORMBUDDY_DEMO_PASSWORD.")


if __name__ == "__main__":
    try:
        main()
    except FileNotFoundError as error:
        raise SystemExit(f"Не найден файл или команда {error.filename}. Проверь наличие требуемых инструментов.") from None
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"Команда {error.cmd[0]} завершилась с кодом {error.returncode}.") from None
