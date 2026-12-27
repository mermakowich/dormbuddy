#!/usr/bin/env python3
"""Operate one named DormBuddy server installation with a verified image."""
import argparse
import getpass
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile

from build import PLATFORMS, ROOT, sha_file

LABEL = "org.dormbuddy.server.installation"
HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
PROJECT = re.compile(r"dormbuddy-[a-z0-9][a-z0-9-]{2,39}")
SECRET_KEYS = {"POSTGRES_PASSWORD", "SESSION_SECRET", "ADMIN_PASSWORD", "ADMIN_GATE"}
SETTINGS = SECRET_KEYS | {
    "INSTALLATION_ID", "PUBLIC_HOST", "TLS_MODE", "BIND_IPV4", "HTTP_PORT",
    "HTTPS_PORT", "HTTPS_SUFFIX", "EDGE_SUBNET", "BACKEND_SUBNET", "CADDY_IP",
}
NETWORKS = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
MAX_DUMP = 1024**3


def run(cmd, *, quiet=True, accepted=(0,), **kwargs):
    result = subprocess.run(cmd, check=False, **kwargs)
    if result.returncode not in accepted:
        # Docker/driver diagnostics can contain connection settings.
        raise SystemExit(f"Command failed (status {result.returncode})."
                         if quiet else f"Command failed: {cmd[0]} (status {result.returncode}).")
    return result


def docker_text(*args):
    return run(("docker", *args), capture_output=True, text=True).stdout.strip()


def strong_secret(value):
    markers = (
        "placeholder", "changeme", "change-me", "password", "example", "replace-me",
        "dormbuddy", "adminadmin", "testtest", "0123456789", "abcdefghij",
    )
    return (32 <= len(value) <= 128 and value.isascii() and value.isprintable()
            and not any(char.isspace() for char in value) and len(set(value)) >= 15
            and not any(marker in value.lower() for marker in markers))


def fresh_secret():
    while not strong_secret(value := secrets.token_urlsafe(48)):
        pass
    return value


def private(path, directory=False):
    mode = path.lstat().st_mode
    if mode & 0o077 or not (stat.S_ISDIR(mode) if directory else stat.S_ISREG(mode)):
        raise SystemExit("Use a private path (0700 directory or 0600 regular file).")


def read_settings(path):
    private(path)
    try:
        pairs = [line.split("=", 1) for line in path.read_text().splitlines() if line and not line.startswith("#")]
        config = dict(pairs)
        if len(pairs) != len(config) or config.keys() != SETTINGS:
            raise ValueError
        validate_settings(config)
    except ValueError:
        raise SystemExit("Invalid private settings file.") from None
    return config


def validate_settings(config):
    for key in SECRET_KEYS:
        if not strong_secret(config[key]):
            raise ValueError
    if len({config[key] for key in SECRET_KEYS}) != 4:
        raise ValueError
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", config["POSTGRES_PASSWORD"]):
        raise ValueError
    if not re.fullmatch(r"[a-f\d]{32}", config["INSTALLATION_ID"]):
        raise ValueError
    domain = config["PUBLIC_HOST"]
    if len(domain) > 253 or not HOST.fullmatch(domain):
        raise ValueError
    mode = config["TLS_MODE"]
    address = ipaddress.IPv4Address(config["BIND_IPV4"])
    http, https = int(config["HTTP_PORT"]), int(config["HTTPS_PORT"])
    if http == https or not all(0 < port <= 65535 for port in (http, https)):
        raise ValueError
    if config["HTTPS_SUFFIX"] != ("" if https == 443 else f":{https}"):
        raise ValueError
    if mode == "internal" and (not address.is_loopback or not domain.endswith(".test")):
        raise ValueError
    if mode == "public" and (address.is_loopback or (http, https) != (80, 443) or domain.endswith(".test")):
        raise ValueError
    if mode not in {"public", "internal"}:
        raise ValueError
    edge = ipaddress.IPv4Network(config["EDGE_SUBNET"])
    backend = ipaddress.IPv4Network(config["BACKEND_SUBNET"])
    for network in (edge, backend):
        if network.num_addresses < 8 or not any(network.subnet_of(private) for private in NETWORKS):
            raise ValueError
    if edge.overlaps(backend) or ipaddress.IPv4Address(config["CADDY_IP"]) not in edge:
        raise ValueError
    if ipaddress.IPv4Address(config["CADDY_IP"]) in {edge.network_address, edge.broadcast_address, edge[1]}:
        raise ValueError


def initialize(args):
    config = {key: fresh_secret() for key in SECRET_KEYS}
    if args.restore_from_settings:
        config["ADMIN_PASSWORD"] = read_settings(args.restore_from_settings)["ADMIN_PASSWORD"]
    elif args.choose_owner_secrets:
        if not sys.stdin.isatty():
            raise SystemExit("Owner settings require an interactive terminal.")
        for key in ("ADMIN_PASSWORD", "ADMIN_GATE"):
            value = getpass.getpass(f"{key} (empty to generate): ")
            if value:
                config[key] = value
    edge = ipaddress.IPv4Network(args.edge)
    config.update(
        INSTALLATION_ID=secrets.token_hex(16),
        PUBLIC_HOST=args.domain.lower(),
        TLS_MODE=args.tls,
        BIND_IPV4=args.bind,
        HTTP_PORT=str(args.http),
        HTTPS_PORT=str(args.https),
        HTTPS_SUFFIX="" if args.https == 443 else f":{args.https}",
        EDGE_SUBNET=str(edge),
        BACKEND_SUBNET=args.backend,
        CADDY_IP=str(edge[2]),
    )
    try:
        validate_settings(config)
    except ValueError:
        raise SystemExit("Check domain, bind address, ports, network ranges and owner secrets.") from None
    args.env.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(args.env, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
        stream.writelines(f"{key}={value}\n" for key, value in sorted(config.items()))
    print("Private server settings created.")


def read_release(path, *, loaded=True):
    try:
        release = json.loads(path.read_text())
        platform = release["platform"]
        digest = release["source_sha256"]
        if platform not in PLATFORMS or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError
        if release["image"] != f"local/dormbuddy-server:{digest}-{platform.split('/')[1]}":
            raise ValueError
        if loaded:
            image = json.loads(docker_text("image", "inspect", release["image"]))[0]
            accepted_ids = {release["image_id"], release.get("image_config_id")}
            if (image["Id"] not in accepted_ids or f"{image['Os']}/{image['Architecture']}" != platform
                    or image["Config"]["Labels"]["org.dormbuddy.source-sha256"] != digest):
                raise ValueError
    except (ValueError, KeyError, TypeError, IndexError):
        raise SystemExit("Invalid release metadata or loaded image.") from None
    return release


class Installation:
    def __init__(self, project, settings, release):
        if not PROJECT.fullmatch(project):
            raise SystemExit("Project must have a dedicated name in the form dormbuddy-NAME.")
        self.project = project
        self.settings = settings
        self.prefix = (
            "docker", "compose", "--project-directory", str(ROOT), "--env-file", "/dev/null",
            "-p", project, "-f", str(ROOT / "compose.server.yaml"),
        )
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("COMPOSE_")}
        self.env.update(settings, DORMBUDDY_IMAGE=release["image"], DORMBUDDY_PLATFORM=release["platform"])

    def owns_resources(self):
        for kind in ("container", "network", "volume"):
            options = ("--all",) if kind == "container" else ()
            found = docker_text(
                kind, "ls", *options, "--filter", f"label=com.docker.compose.project={self.project}",
                "--format", '{{.Name}}' if kind == "volume" else '{{.ID}}',
            )
            if found:
                resources = json.loads(docker_text(kind, "inspect", *found.splitlines()))
                for resource in resources:
                    labels = resource.get("Config", {}).get("Labels") if kind == "container" else resource["Labels"]
                    if (labels or {}).get(LABEL) != self.settings["INSTALLATION_ID"]:
                        raise SystemExit("Found a Docker resource assigned to a different installation.")
        for kind, suffixes in (("volume", ("pgdata", "caddy-data", "caddy-config")), ("network", ("edge", "backend"))):
            for suffix in suffixes:
                resources = docker_text(kind, "ls", "--format", "{{.Name}}").splitlines()
                name = f"{self.project}_{suffix}"
                if name in resources:
                    resource = json.loads(docker_text(kind, "inspect", name))[0]
                    if (resource["Labels"] or {}).get(LABEL) != self.settings["INSTALLATION_ID"]:
                        raise SystemExit("Found a resource name collision with a different installation.")

    def invoke(self, *args, mutate=False, capture=False, interactive=False, **kwargs):
        if mutate:
            self.owns_resources()
        return run(
            (*self.prefix, *args), env=self.env,
            stdout=subprocess.PIPE if capture else (None if interactive else subprocess.DEVNULL),
            stderr=None if interactive else subprocess.PIPE, **kwargs,
        )

    def sql(self, query):
        return self.invoke(
            "exec", "-T", "db", "psql", "-XAt", "-h", "/var/run/postgresql", "-U", "dormbuddy",
            "-d", "dormbuddy", "-v", "ON_ERROR_STOP=1", "-c", query, capture=True,
        ).stdout.decode().strip()

    def check_schema(self):
        heads = self.invoke(
            "run", "--rm", "--no-deps", "-T", "bootstrap", "alembic", "heads", capture=True, mutate=True,
        ).stdout.decode().splitlines()
        if len(heads) != 1 or not heads[0].split() or heads[0].split()[0] != self.sql("SELECT version_num FROM alembic_version"):
            raise SystemExit("Database revision differs from this release. Migrate or restore a matching backup.")

    def backup(self, output):
        output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        private(output.parent, directory=True)
        if output.suffix != ".dump" or output.exists() or output.with_suffix(".sha256").exists():
            raise SystemExit("Use a new private .dump path.")
        existing = list(output.parent.glob("*.dump"))
        if len(existing) >= 3 or sum(path.stat().st_size for path in existing) >= 2 * MAX_DUMP:
            raise SystemExit("Archive an older backup off-host before making another local backup.")
        with tempfile.NamedTemporaryFile(dir=output.parent) as temp:
            with subprocess.Popen(
                (*self.prefix, "exec", "-T", "db", "pg_dump", "-U", "dormbuddy", "-d", "dormbuddy",
                 "-Fc", "--no-owner", "--no-acl"),
                env=self.env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            ) as process:
                while data := process.stdout.read(1024 * 1024):
                    if temp.tell() + len(data) > MAX_DUMP:
                        process.terminate()
                        raise SystemExit("Backup exceeds the 1 GiB local cap.")
                    temp.write(data)
                if process.wait():
                    raise SystemExit("Backup failed.")
            temp.flush()
            os.fsync(temp.fileno())
            with open(temp.name, "rb") as stream:
                self.invoke("exec", "-T", "db", "pg_restore", "-l", stdin=stream)
            digest = sha_file(Path(temp.name))
            os.link(temp.name, output)
        with os.fdopen(os.open(output.with_suffix(".sha256"), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
            stream.write(digest + "\n")
        print("Private backup and checksum saved.")

    def restore(self, source):
        checksum = source.with_suffix(".sha256")
        private(source)
        private(checksum)
        if source.stat().st_size > MAX_DUMP or sha_file(source) != checksum.read_text().strip():
            raise SystemExit("Backup size or checksum is invalid.")
        self.owns_resources()
        if self.sql("SELECT to_regclass('public.alembic_version') IS NULL AND NOT EXISTS ("
                    "SELECT 1 FROM pg_class WHERE relnamespace = 'public'::regnamespace);") != "t":
            raise SystemExit("Restore requires a separate installation with a fresh database.")
        with source.open("rb") as stream:
            self.invoke(
                "exec", "-T", "db", "pg_restore", "-U", "dormbuddy", "-d", "dormbuddy",
                "--single-transaction", "--exit-on-error", "--no-owner", "--no-acl", stdin=stream, mutate=True,
            )
        print("Restored into the separate database.")


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path)
    parser.add_argument("--project")
    parser.add_argument("--release", type=Path)
    actions = parser.add_subparsers(dest="action", required=True)
    init = actions.add_parser("init")
    init.add_argument("--domain", required=True)
    init.add_argument("--tls", choices=("public", "internal"), default="public")
    init.add_argument("--bind", default="0.0.0.0")
    init.add_argument("--http", type=int, default=80)
    init.add_argument("--https", type=int, default=443)
    init.add_argument("--edge", required=True)
    init.add_argument("--backend", required=True)
    owner = init.add_mutually_exclusive_group()
    owner.add_argument("--restore-from-settings", type=Path)
    owner.add_argument("--choose-owner-secrets", action="store_true")
    for action in ("load", "check", "db-up", "migrate", "seed", "up", "pause", "stop", "status", "ca"):
        actions.add_parser(action)
    actions.add_parser("backup").add_argument("path", type=Path)
    actions.add_parser("restore").add_argument("path", type=Path)
    actions.add_parser("issue").add_argument("email")
    args = parser.parse_args()
    if args.action == "init":
        if not args.env:
            parser.error("--env required")
        return initialize(args)
    if not args.release:
        parser.error("--release required")
    if args.action == "load":
        release = read_release(args.release, loaded=False)
        archive = args.release.with_name("image.tar")
        if sha_file(archive) != release["archive_sha256"]:
            raise SystemExit("Image archive checksum mismatch.")
        run(("docker", "load", "-i", archive), capture_output=True)
        read_release(args.release)
        return print("Release loaded and verified.")
    if not args.env or not args.project:
        parser.error("--env and --project required")
    release = read_release(args.release)
    install = Installation(args.project, read_settings(args.env), release)
    install.owns_resources()
    action = args.action
    if action == "backup":
        return install.backup(args.path)
    if action == "restore":
        return install.restore(args.path)
    if action == "ca":
        if install.settings["TLS_MODE"] != "internal":
            raise SystemExit("Local CA export requires internal TLS.")
        cert = install.invoke(
            "exec", "-T", "caddy", "cat", "/data/caddy/pki/authorities/local/root.crt", capture=True,
        ).stdout
        return sys.stdout.buffer.write(cert)
    if action == "issue":
        if not sys.stdin.isatty() or not sys.stderr.isatty():
            raise SystemExit("Issuing demo access requires an interactive owner terminal.")
        return install.invoke("exec", "web", "python", "-m", "dormbuddy.seed", "--issue", args.email, mutate=True, interactive=True)
    commands = {
        "check": ("config", "--quiet"),
        "db-up": ("up", "-d", "--wait", "--wait-timeout", "65", "db"),
        "migrate": ("run", "--rm", "--no-deps", "-T", "bootstrap", "alembic", "upgrade", "head"),
        "seed": ("run", "--rm", "--no-deps", "-T", "bootstrap", "python", "-m", "dormbuddy.seed"),
        "up": ("up", "-d", "--wait", "--wait-timeout", "100", "db", "buddy", "web", "caddy"),
        "pause": ("stop", "caddy", "web", "buddy"),
        "stop": ("stop", "caddy", "web", "buddy", "db"),
        "status": ("ps", "--all"),
    }
    if action == "up":
        install.check_schema()
    result = install.invoke(*commands[action], mutate=action not in {"status", "check"}, capture=True)
    if action == "status":
        sys.stdout.write(result.stdout.decode())
    else:
        print(f"{action} OK.")


if __name__ == "__main__":
    try:
        cli()
    except FileExistsError:
        raise SystemExit("Output already exists.") from None
    except OSError:
        raise SystemExit("Could not read or write the requested path.") from None
