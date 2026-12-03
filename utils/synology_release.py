#!/usr/bin/env python3
"""Operator-run, digest-pinned Compose releases for the bundled PostgreSQL setup."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone


IMAGE = re.compile(r"^ghcr\.io/(?:agregorin|dgazr)/ourschool-(backend|frontend)@sha256:[0-9a-f]{64}$")
PROJECT = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class ReleaseError(Exception):
    pass


def run(args, *, output=None, input_file=None):
    # Never print captured output: Compose configuration and errors may contain secrets.
    try:
        with open(os.devnull, "wb") as null:
            result = subprocess.run(args, stdin=input_file, stdout=output or subprocess.PIPE,
                                    stderr=null, check=False)
    except OSError as exc:
        raise ReleaseError("Could not start required command") from exc
    if result.returncode:
        raise ReleaseError("A required command failed: " + " ".join(args[:3]))
    return result.stdout


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ReleaseError("Cannot read valid JSON: " + str(path)) from exc


def pinned(value, component):
    match = IMAGE.fullmatch(value or "")
    return bool(match and match.group(1) == component)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def save_json(path, obj):
    path.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)


def load_settings(path):
    settings = read_json(path)
    root = Path(settings["directory"]).resolve(strict=True)
    if not PROJECT.fullmatch(settings["project"]):
        raise ReleaseError("Invalid Compose project name")
    files = [Path(f) if Path(f).is_absolute() else root / f for f in settings["compose_files"]]
    if not files or any(not f.is_file() for f in files):
        raise ReleaseError("All Compose files must exist")
    envfile = Path(settings["env_file"])
    envfile = envfile if envfile.is_absolute() else root / envfile
    if not envfile.is_file():
        raise ReleaseError("Compose environment file must exist")
    state = Path(settings["state_directory"]).resolve()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(state, 0o700)
    return settings, root, files, envfile, state


def compose(settings, root, files, envfile, override=None):
    args = ["docker", "compose", "--project-name", settings["project"],
            "--project-directory", str(root), "--env-file", str(envfile)]
    for path in files + ([override] if override else []):
        args += ["-f", str(path)]
    return args


def config(args):
    try:
        return json.loads(run(args + ["config", "--format", "json"]))
    except ValueError as exc:
        raise ReleaseError("Compose returned invalid configuration") from exc


def check_db(cfg):
    # Deliberately fail closed for external or ambiguous DB topologies.
    services = cfg.get("services", {})
    backend = services.get("backend", {}).get("environment", {})
    db = services.get("db", {}).get("environment", {})
    if (not db or backend.get("DATABASE_URL") or backend.get("DATABASE_HOST", "db") != "db"
            or str(backend.get("DATABASE_PORT", "5432")) != "5432"
            or backend.get("DATABASE_NAME", "ourschool") != db.get("POSTGRES_DB", "ourschool")
            or backend.get("DATABASE_USER", "postgres") != db.get("POSTGRES_USER", "postgres")):
        raise ReleaseError("Database topology is not the supported bundled PostgreSQL service")


def image_override(path, images):
    save_json(path, {"services": {name: {"image": images[name]} for name in ("backend", "frontend")}})


def service_id(args, name):
    ids = run(args + ["ps", "-q", name]).decode().split()
    if len(ids) != 1:
        raise ReleaseError("Expected exactly one running " + name + " container")
    return ids[0]


def live_images(args):
    images = {}
    for service in ("backend", "frontend"):
        raw = run(["docker", "inspect", service_id(args, service)])
        image = json.loads(raw)[0]["Config"]["Image"]
        if not pinned(image, service):
            raise ReleaseError("Current " + service + " must already use a pinned approved image")
        images[service] = image
    return images


def health(args, service, expected_image, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            container = json.loads(run(["docker", "inspect", service_id(args, service)]))[0]
            status = container["State"].get("Health", {}).get("Status")
            if container["State"].get("Running") and status == "healthy" and container["Config"]["Image"] == expected_image:
                return
        except ReleaseError:
            pass
        time.sleep(2)
    raise ReleaseError(service + " did not become healthy on the requested image")


def deploy(settings, root, files, envfile, state, manifest):
    release = read_json(manifest)
    images = {name: release.get(name, "") for name in ("backend", "frontend")}
    if any(not pinned(images[name], name) or "/agregorin/" not in images[name] for name in images):
        raise ReleaseError("Release must specify both custom images by immutable digest")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+-gregorin\.[1-9][0-9]*", release.get("version", "")):
        raise ReleaseError("Release version is invalid")
    if not re.fullmatch(r"[0-9a-f]{40}", release.get("source_commit", "")):
        raise ReleaseError("Release source commit must be a full Git SHA")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", release.get("migration_revision", "")):
        raise ReleaseError("Expected migration revision is required")
    if release.get("risk") not in ("routine", "high"):
        raise ReleaseError("Release risk must be routine or high")
    if release["risk"] == "high":
        raise ReleaseError("High-risk releases require a separate restore and application rehearsal; use the manual runbook")
    if (state / "needs-recovery").exists():
        raise ReleaseError("An earlier deployment needs operator review and rollback")
    active = state / "current-images.json"
    base_files = files + ([active] if active.exists() else [])
    args = compose(settings, root, base_files, envfile)
    before = config(args)
    check_db(before)
    previous = live_images(args)
    service_id(args, "db")
    for service in ("backend", "frontend"):
        health(args, service, previous[service], int(settings.get("health_timeout", 180)))
    db_health = json.loads(run(args + ["exec", "-T", "backend", "curl", "-fsS", "http://localhost:8000/health/db"]))
    if db_health.get("status") != "healthy" or db_health.get("migration_version") in (None, "unknown", "not_initialized"):
        raise ReleaseError("Existing application database is not verified")
    if db_health["migration_version"] != release["migration_revision"]:
        raise ReleaseError("Current and expected migration revisions differ; use the high-risk manual procedure")
    check = run(args + ["exec", "-T", "db", "sh", "-c", "exec psql -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\" -tAc \"SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'\""])
    if int(check.strip()) < 2:
        raise ReleaseError("Database appears empty; refusing to start application images")
    users = run(args + ["exec", "-T", "db", "sh", "-c", 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT count(*) FROM users"'])
    if int(users.strip()) < 1:
        raise ReleaseError("Database has no users; refusing to trigger initial seeding")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    folder = state / stamp
    folder.mkdir(mode=0o700)
    record = {"status": "preparing", "release": release.get("version", ""),
              "previous": previous, "images": images, "project": settings["project"],
              "compose_files": [str(x) for x in files], "env_file": str(envfile), "created": stamp}
    try:
        # Keep sensitive files private; never copy interpolated Compose output into logs.
        for i, source in enumerate(files + [envfile]):
            target = folder / ("config-" + str(i))
            shutil.copyfile(source, target)
            os.chmod(target, 0o600)
        record["config_hashes"] = [sha256(x) for x in files + [envfile]]
        override = folder / "images.json"
        image_override(override, images)
        after_args = compose(settings, root, base_files, envfile, override)
        after = config(after_args)
        check_db(after)
        for name in images:
            before["services"][name]["image"] = after["services"][name]["image"]
        if before != after:
            raise ReleaseError("Release override changes more than the two image references")
        save_json(folder / "history.json", record)
        # Pull before backup so a failed pull never triggers service recreation.
        run(after_args + ["pull", "backend", "frontend"])
        for name in images:
            image = json.loads(run(["docker", "image", "inspect", images[name]]))[0]
            labels = image.get("Config", {}).get("Labels", {}) or {}
            if (labels.get("org.opencontainers.image.source") != "https://github.com/agregorin/ourschool"
                    or labels.get("org.opencontainers.image.revision") != release["source_commit"]
                    or labels.get("org.opencontainers.image.version") != "v" + release["version"]):
                raise ReleaseError(name + " image labels do not match the approved release")
        backup = folder / "postgres.dump"
        with open(backup, "xb") as out:
            os.chmod(backup, 0o600)
            run(args + ["exec", "-T", "db", "sh", "-c",
                        'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc'], output=out)
        if backup.stat().st_size == 0:
            raise ReleaseError("PostgreSQL backup is empty")
        with backup.open("rb") as archive:
            run(args + ["exec", "-T", "db", "pg_restore", "--list"], input_file=archive)
        record["backup_sha256"] = sha256(backup)
        (folder / "postgres.dump.sha256").write_text(record["backup_sha256"] + "  postgres.dump\n", encoding="ascii")
        os.chmod(folder / "postgres.dump.sha256", 0o600)
        record["status"] = "deploying"
        save_json(folder / "history.json", record)
        if sha256(backup) != record["backup_sha256"]:
            raise ReleaseError("Backup checksum verification failed")
        (state / "needs-recovery").write_text(stamp + "\n", encoding="ascii")
        os.chmod(state / "needs-recovery", 0o600)
        for service in ("backend", "frontend"):
            run(after_args + ["up", "-d", "--no-deps", service])
            health(after_args, service, images[service], int(settings.get("health_timeout", 180)))
        # Query backend's database-aware endpoint; neither credentials nor body are logged.
        body = run(after_args + ["exec", "-T", "backend", "curl", "-fsS", "http://localhost:8000/health/db"])
        status = json.loads(body)
        if status.get("status") != "healthy" or status.get("migration_version") != release["migration_revision"]:
            raise ReleaseError("Database health or migration status is not verified")
        record["status"] = "deployed"
        record["migration_version"] = status["migration_version"]
        save_json(folder / "history.json", record)
        temp_active = state / ("current-" + stamp + ".json")
        image_override(temp_active, images)
        os.replace(temp_active, active)
        (state / "needs-recovery").unlink()
        print("Deployment healthy. History:", folder)
    except Exception:
        record["status"] = "failed; review before rollback"
        save_json(folder / "history.json", record)
        raise


def rollback(settings, root, files, envfile, folder, acknowledge):
    if not acknowledge:
        raise ReleaseError("Rollback requires --database-compatible after reviewing migrations and data")
    record = read_json(folder / "history.json")
    pending = folder.parent / "needs-recovery"
    if pending.exists() and pending.read_text(encoding="ascii").strip() != record.get("created"):
        raise ReleaseError("Rollback must use the history for the interrupted deployment")
    if record.get("project") != settings["project"] or record.get("compose_files") != [str(x) for x in files] or record.get("env_file") != str(envfile):
        raise ReleaseError("Current project or file paths do not match the recorded deployment")
    if [sha256(x) for x in files + [envfile]] != record.get("config_hashes"):
        raise ReleaseError("Compose or environment files changed; review and restore configuration manually")
    backup = folder / "postgres.dump"
    if not backup.is_file() or not record.get("backup_sha256") or sha256(backup) != record["backup_sha256"]:
        raise ReleaseError("Recorded PostgreSQL backup is missing or failed its checksum")
    previous = record["previous"]
    if any(not pinned(previous.get(name), name) for name in ("backend", "frontend")):
        raise ReleaseError("Recorded rollback images are not pinned")
    override = folder / "rollback-images.json"
    image_override(override, previous)
    args = compose(settings, root, files, envfile, override)
    check_db(config(args))
    run(args + ["pull", "backend", "frontend"])
    record["rollback"] = "in progress; review after interruption"
    save_json(folder / "history.json", record)
    pending.write_text(record["created"] + "\n", encoding="ascii")
    os.chmod(pending, 0o600)
    for service in ("backend", "frontend"):
        run(args + ["up", "-d", "--no-deps", service])
        health(args, service, previous[service], int(settings.get("health_timeout", 180)))
    status = json.loads(run(args + ["exec", "-T", "backend", "curl", "-fsS", "http://localhost:8000/health/db"]))
    if status.get("status") != "healthy" or status.get("migration_version") in (None, "unknown", "not_initialized"):
        raise ReleaseError("Rollback database health or migration status is not verified")
    temp_active = folder.parent / ("current-rollback-" + record["created"] + ".json")
    image_override(temp_active, previous)
    os.replace(temp_active, folder.parent / "current-images.json")
    record["rollback"] = "images restored; database not restored"
    save_json(folder / "history.json", record)
    (folder.parent / "needs-recovery").unlink(missing_ok=True)
    print("Rollback images healthy; database was not restored. History:", folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings", default="ourschool-deploy.json")
    sub = parser.add_subparsers(dest="action", required=True)
    d = sub.add_parser("deploy")
    d.add_argument("manifest")
    r = sub.add_parser("rollback")
    r.add_argument("history_directory")
    r.add_argument("--database-compatible", action="store_true")
    args = parser.parse_args()
    try:
        settings, root, files, envfile, state = load_settings(args.settings)
        lock = state / "release.lock"
        try:
            descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise ReleaseError("Another release is running or a stale release lock needs review") from exc
        try:
            os.close(descriptor)
            if args.action == "deploy":
                deploy(settings, root, files, envfile, state, args.manifest)
            else:
                folder = Path(args.history_directory).resolve(strict=True)
                if folder.parent != state:
                    raise ReleaseError("History directory must be directly inside the configured state directory")
                rollback(settings, root, files, envfile, folder, args.database_compatible)
        finally:
            lock.unlink(missing_ok=True)
    except (ReleaseError, OSError, KeyError, ValueError) as exc:
        print("Release stopped:", str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
