#!/usr/bin/env python3
"""Build a release from an allowlisted snapshot of the working tree."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
PLATFORMS = ("linux/amd64", "linux/arm64")
ATTRIBUTION = Path("dormbuddy/static/media/attribution.html")
FIXED = (
    "pyproject.toml", "uv.lock", "alembic.ini", "scripts/buddy_mock.py",
    "deploy/Dockerfile", "deploy/Caddyfile", "deploy/tls-internal.caddy", "deploy/tls-public.caddy",
    ATTRIBUTION, "dormbuddy/static/credits.css", "dormbuddy/static/media/manifest.json",
)
STATIC_REFERENCE = re.compile(r"""(?P<quote>["'])(?P<url>/static/[^"'{}<>\s]+)(?P=quote)""")
REFERENCE_TYPES = {".html", ".css", ".js", ".json", ".py"}
STATIC_TYPES = {".css", ".js", ".json", ".png", ".svg", ".ttf", ".txt", ".webp", ".woff2"}


def source_paths():
    paths = {ROOT / item for item in FIXED}
    paths.update((ROOT / "dormbuddy").glob("*.py"))
    paths.update((ROOT / "dormbuddy/templates").rglob("*.html"))
    paths.update(path for path in (ROOT / "dormbuddy/static").rglob("*") if path.suffix in STATIC_TYPES)
    paths.update(path for path in (ROOT / "migrations").rglob("*") if path.suffix in {".py", ".mako"})
    for path in sorted(paths):
        relative = path.relative_to(ROOT)
        if any(part.startswith(".") or part.casefold() in {"secrets", "backups", "pgdata"} for part in relative.parts):
            continue
        if not path.is_file() or ROOT.resolve() / relative != path.resolve():
            raise SystemExit(f"Unexpected source path: {relative}")
        yield path, relative


def verify_static_references(paths, tree):
    # Literal shared URLs and manifest assets must survive the allowlist.
    for relative in sorted(paths):
        if relative.parts[0] != "dormbuddy" or relative.suffix not in REFERENCE_TYPES:
            continue
        for match in STATIC_REFERENCE.finditer((tree / relative).read_text(encoding="utf-8")):
            url_path = urlsplit(match["url"]).path
            if url_path.endswith("/"):
                continue
            asset = Path("dormbuddy") / url_path.lstrip("/")
            if asset not in paths:
                raise SystemExit(f"Referenced asset is missing from the server context: {asset} ({relative})")


def source_digest(snapshot=None):
    paths = dict(source_paths())
    records = []
    for path, relative in paths.items():
        if snapshot is not None:
            copied = snapshot / relative
            copied.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, copied)
            path = copied
        records.append((relative.as_posix(), sha_file(path)))
    verify_static_references(set(paths.values()), snapshot or ROOT)
    payload = json.dumps(records, separators=(",", ":"), ensure_ascii=True).encode()
    return hashlib.sha256(payload).hexdigest(), len(records)


def sha_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def docker(*args):
    return subprocess.check_output(("docker", *args), text=True).strip()


def build(platform, output):
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    with TemporaryDirectory(prefix="context-", dir=output) as temp:
        snapshot = Path(temp)
        digest, files = source_digest(snapshot)
        if (digest, files) != source_digest():
            raise SystemExit("Source changed during snapshot. Retry in a new directory.")
        tag = f"local/dormbuddy-server:{digest}-{platform.split('/')[1]}"
        subprocess.run(
            (
                "docker", "buildx", "build", "--load", "--platform", platform,
                "--build-arg", f"SOURCE_SHA256={digest}", "-t", tag,
                "-f", str(snapshot / "deploy/Dockerfile"), str(snapshot),
            ),
            check=True,
        )
    image = json.loads(docker("image", "inspect", tag))[0]
    if f"{image['Os']}/{image['Architecture']}" != platform:
        raise SystemExit("Built image platform does not match the requested platform.")
    archive = output / "image.tar"
    subprocess.run(("docker", "save", "-o", archive, tag), check=True)
    with tarfile.open(archive, "r") as bundle:
        entries = json.load(bundle.extractfile("manifest.json"))
        entry, = [item for item in entries if tag in item["RepoTags"]]
        config_id = "sha256:" + Path(entry["Config"]).name.removesuffix(".json")
    metadata = {
        "platform": platform,
        "image": tag,
        "image_id": image["Id"],
        "image_config_id": config_id,
        "image_bytes": image["Size"],
        "source_sha256": digest,
        "source_files": files,
        "archive_sha256": sha_file(archive),
        "archive_bytes": archive.stat().st_size,
    }
    (output / "release.json").write_text(json.dumps(metadata, indent=2) + "\n")
    print(json.dumps(metadata, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=PLATFORMS, default="linux/amd64")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--fingerprint", action="store_true")
    args = parser.parse_args()
    if args.fingerprint:
        digest, files = source_digest()
        print(json.dumps({"source_sha256": digest, "source_files": files}))
    else:
        if args.output is None:
            parser.error("--output is required for a build")
        build(args.platform, args.output)
