#!/usr/bin/env python3
"""Operator-run, digest-pinned Compose releases for the bundled PostgreSQL setup."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
import tempfile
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
    atomic_write(path, (json.dumps(obj, indent=2) + "\n").encode(), 0o600)


def atomic_write(path, data, mode):
    fd, temp = tempfile.mkstemp(prefix=".ourschool-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def file_metadata(path):
    info = path.stat()
    return {"uid": info.st_uid, "gid": info.st_gid, "mode": stat.S_IMODE(info.st_mode)}


def atomic_compose_write(path, data, expected):
    """Replace only after ownership, group and mode are reproduced and checked."""
    if os.name != "posix" or not hasattr(os, "chown"):
        raise ReleaseError("Compose file metadata preservation requires POSIX ownership support")
    if file_metadata(path) != expected:
        raise ReleaseError("Compose file ownership or permissions changed")
    fd, temp = tempfile.mkstemp(prefix=".ourschool-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        current = file_metadata(Path(temp))
        if (current["uid"], current["gid"]) != (expected["uid"], expected["gid"]):
            os.chown(temp, expected["uid"], expected["gid"])
        os.chmod(temp, expected["mode"])
        if file_metadata(Path(temp)) != expected or file_metadata(path) != expected:
            raise ReleaseError("Cannot preserve Compose file ownership or permissions")
        os.replace(temp, path)
    except OSError as exc:
        raise ReleaseError("Cannot preserve Compose file ownership or permissions") from exc
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def image_file(settings, root, files):
    path = Path(settings.get("image_compose_file", "docker-compose.yml"))
    path = (path if path.is_absolute() else root / path).resolve()
    if path not in [f.resolve() for f in files]:
        raise ReleaseError("image_compose_file must be one of the configured Compose files")
    return path


def replace_images(data, images):
    """Edit only direct, literal image fields; reject ambiguous Compose layouts."""
    try:
        lines = data.decode("utf-8").splitlines(keepends=True)
    except UnicodeError as exc:
        raise ReleaseError("Compose file must be UTF-8") from exc
    section = False
    service = None
    service_indent = None
    found = {}
    for index, line in enumerate(lines):
        body = line.rstrip("\r\n")
        if re.match(r"^services:\s*(?:#.*)?$", body):
            if section or found:
                raise ReleaseError("Ambiguous services section")
            section = True
            continue
        if section and re.match(r"^[^ #\t][^:]*:", body):
            section = False
            service = None
        if not section:
            continue
        header = re.match(r"^( +)([A-Za-z0-9_.-]+):\s*(?:#.*)?$", body)
        if header and service_indent is None:
            service_indent = len(header.group(1))
        if header and len(header.group(1)) == service_indent:
            service = header.group(2) if header.group(2) in ("backend", "frontend") else None
            indent = service_indent
            if service:
                if service in found:
                    raise ReleaseError("Duplicate service definition")
                found[service] = None
            continue
        if service:
            match = re.match(r"^( +)image:([ \t]*)(\"[^\"]*\"|'[^']*'|[^ \t#]+)([ \t]*(?:#.*)?)$", body)
            if match and len(match.group(1)) == indent + 2:
                old = match.group(3)
                quote = old[0] if old[0] in "\"'" else ""
                literal = old[1:-1] if quote else old
                if found[service] is not None or not pinned(literal, service):
                    raise ReleaseError("Image field must be a unique literal approved digest")
                found[service] = literal
                ending = line[len(body):]
                lines[index] = match.group(1) + "image:" + match.group(2) + quote + images[service] + quote + match.group(4) + ending
    if set(found) != {"backend", "frontend"} or any(v is None for v in found.values()):
        raise ReleaseError("Compose file must contain direct literal backend and frontend image fields")
    return "".join(lines).encode("utf-8"), found


def validate_running(record, current, pending, active):
    previous, target = record["previous"], record["images"]
    if pending:
        if pending != record["created"] or any(current[n] not in (previous[n], target[n]) for n in previous):
            raise ReleaseError("Running images do not match the interrupted deployment")
    elif (record.get("status") != "deployed" or not active or active.get("history") != record["created"]
          or current != target):
        raise ReleaseError("Running images or active history do not match the selected deployment")


def verify_revision(status, expected):
    if not expected or status.get("status") != "healthy" or status.get("migration_version") != expected:
        raise ReleaseError("Database health or expected migration revision is not verified")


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
    if (state / "current-images.json").exists():
        raise ReleaseError("Legacy image override requires operator reconciliation before use")
    target_file = image_file(settings, root, files)
    args = compose(settings, root, files, envfile)
    before = config(args)
    check_db(before)
    previous = live_images(args)
    proposed, literal = replace_images(target_file.read_bytes(), images)
    if literal != previous or any(before["services"][n].get("image") != previous[n] for n in previous):
        raise ReleaseError("Running images do not match the authoritative Compose file")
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
              "compose_files": [str(x) for x in files], "env_file": str(envfile), "created": stamp,
              "image_compose_file": str(target_file), "migration_revision": db_health["migration_version"],
              "compose_metadata": file_metadata(target_file)}
    try:
        # Keep sensitive files private; never copy interpolated Compose output into logs.
        for i, source in enumerate(files + [envfile]):
            target = folder / ("config-" + str(i))
            shutil.copyfile(source, target)
            os.chmod(target, 0o600)
        record["config_hashes"] = [sha256(x) for x in files + [envfile]]
        record["target_hash"] = hashlib.sha256(proposed).hexdigest()
        fd, temporary = tempfile.mkstemp(prefix=".ourschool-compose-", suffix=".yml", dir=target_file.parent)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(proposed)
            trial_files = [Path(temporary) if f.resolve() == target_file else f for f in files]
            after = config(compose(settings, root, trial_files, envfile))
        finally:
            os.unlink(temporary)
        check_db(after)
        for name in images:
            if after["services"][name].get("image") != images[name]:
                raise ReleaseError("Another Compose file overrides the requested image")
            before["services"][name]["image"] = after["services"][name]["image"]
        if before != after:
            raise ReleaseError("Compose edit changes more than the two image references")
        save_json(folder / "history.json", record)
        # Pull before backup so a failed pull never triggers service recreation.
        for name in images:
            run(["docker", "pull", images[name]])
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
        if [sha256(x) for x in files + [envfile]] != record["config_hashes"] or live_images(args) != previous:
            raise ReleaseError("Configuration or running images changed during preflight")
        atomic_write(state / "needs-recovery", (stamp + "\n").encode(), 0o600)
        atomic_compose_write(target_file, proposed, record["compose_metadata"])
        for service in ("backend", "frontend"):
            run(args + ["up", "-d", "--no-deps", service])
            health(args, service, images[service], int(settings.get("health_timeout", 180)))
        # Query backend's database-aware endpoint; neither credentials nor body are logged.
        body = run(args + ["exec", "-T", "backend", "curl", "-fsS", "http://localhost:8000/health/db"])
        status = json.loads(body)
        if status.get("status") != "healthy" or status.get("migration_version") != release["migration_revision"]:
            raise ReleaseError("Database health or migration status is not verified")
        record["status"] = "deployed"
        record["migration_version"] = status["migration_version"]
        save_json(folder / "history.json", record)
        save_json(state / "active-deployment.json", {"history": stamp})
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
    pending_id = pending.read_text(encoding="ascii").strip() if pending.exists() else None
    if record.get("created") != folder.name:
        raise ReleaseError("History identity does not match its directory")
    if record.get("project") != settings["project"] or record.get("compose_files") != [str(x) for x in files] or record.get("env_file") != str(envfile):
        raise ReleaseError("Current project or file paths do not match the recorded deployment")
    target_file = image_file(settings, root, files)
    if str(target_file) != record.get("image_compose_file"):
        raise ReleaseError("Authoritative Compose file does not match history")
    index = [f.resolve() for f in files].index(target_file)
    hashes = record["config_hashes"]
    for i, path in enumerate(files + [envfile]):
        allowed = {hashes[i]}
        if i == index:
            allowed = {record["target_hash"]} if not pending_id else {hashes[i], record["target_hash"]}
        if sha256(path) not in allowed:
            raise ReleaseError("Compose or environment files changed; review configuration manually")
    backup = folder / "postgres.dump"
    if not backup.is_file() or not record.get("backup_sha256") or sha256(backup) != record["backup_sha256"]:
        raise ReleaseError("Recorded PostgreSQL backup is missing or failed its checksum")
    previous = record["previous"]
    if any(not pinned(group.get(name), name) for group in (previous, record["images"]) for name in ("backend", "frontend")):
        raise ReleaseError("Recorded rollback images are not pinned")
    snapshot = folder / ("config-" + str(index))
    if sha256(snapshot) != hashes[index]:
        raise ReleaseError("Saved Compose file failed its checksum")
    args = compose(settings, root, files, envfile)
    check_db(config(args))
    active_path = folder.parent / "active-deployment.json"
    active = read_json(active_path) if active_path.exists() else None
    validate_running(record, live_images(args), pending_id, active)
    verify_revision(json.loads(run(args + ["exec", "-T", "backend", "curl", "-fsS", "http://localhost:8000/health/db"])), record.get("migration_revision"))
    for name in previous:
        run(["docker", "pull", previous[name]])
    for i, path in enumerate(files + [envfile]):
        allowed = {hashes[i]}
        if i == index:
            allowed = {record["target_hash"]} if not pending_id else {hashes[i], record["target_hash"]}
        if sha256(path) not in allowed:
            raise ReleaseError("Configuration changed during rollback preflight")
    validate_running(record, live_images(args), pending_id, active)
    record["rollback"] = "in progress; review after interruption"
    save_json(folder / "history.json", record)
    atomic_write(pending, (record["created"] + "\n").encode(), 0o600)
    atomic_compose_write(target_file, snapshot.read_bytes(), record["compose_metadata"])
    for service in ("backend", "frontend"):
        run(args + ["up", "-d", "--no-deps", service])
        health(args, service, previous[service], int(settings.get("health_timeout", 180)))
    status = json.loads(run(args + ["exec", "-T", "backend", "curl", "-fsS", "http://localhost:8000/health/db"]))
    verify_revision(status, record.get("migration_revision"))
    save_json(active_path, {"history": None})
    record["rollback"] = "images restored; database not restored"
    save_json(folder / "history.json", record)
    try:
        (folder.parent / "needs-recovery").unlink()
    except FileNotFoundError:
        pass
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
            try:
                lock.unlink()
            except FileNotFoundError:
                pass
    except (ReleaseError, OSError, KeyError, ValueError) as exc:
        print("Release stopped:", str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
