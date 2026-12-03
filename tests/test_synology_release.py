"""Safety checks for the operator-run release helper; no production services."""

import pytest
import os

from utils.synology_release import ReleaseError, check_db, deploy, pinned, replace_images, validate_running, verify_revision


@pytest.mark.skipif(os.name != "posix" or os.geteuid() != 0, reason="requires root in an isolated POSIX test container")
def test_atomic_compose_preserves_owner_group_and_mode_and_fails_closed(tmp_path, monkeypatch):
    import utils.synology_release as helper

    path = tmp_path / "docker-compose.yml"
    path.write_bytes(b"original")
    os.chown(path, 12345, 12346)
    os.chmod(path, 0o644)
    expected = helper.file_metadata(path)
    helper.atomic_compose_write(path, b"deployed", expected)
    assert helper.file_metadata(path) == expected
    assert path.read_bytes() == b"deployed"
    helper.atomic_compose_write(path, b"rolled back", expected)
    assert helper.file_metadata(path) == expected
    assert path.read_bytes() == b"rolled back"
    def denied(*args):
        raise PermissionError("synthetic denial")
    monkeypatch.setattr(helper.os, "chown", denied)
    with pytest.raises(ReleaseError, match="ownership or permissions"):
        helper.atomic_compose_write(path, b"must not replace", expected)
    assert path.read_bytes() == b"rolled back"
    assert helper.file_metadata(path) == expected
    assert sorted(p.name for p in tmp_path.iterdir()) == ["docker-compose.yml"]


def test_only_expected_digest_repositories_and_components_are_accepted():
    good = "ghcr.io/agregorin/ourschool-backend@sha256:" + "a" * 64
    assert pinned(good, "backend")
    assert not pinned(good, "frontend")
    assert not pinned("ghcr.io/agregorin/ourschool-backend:latest", "backend")
    assert not pinned(good.replace("agregorin", "example"), "backend")


def test_ambiguous_or_external_database_is_rejected():
    base = {"services": {"backend": {"environment": {"DATABASE_HOST": "db", "DATABASE_NAME": "school", "DATABASE_USER": "teacher"}},
                         "db": {"environment": {"POSTGRES_DB": "school", "POSTGRES_USER": "teacher"}}}}
    check_db(base)
    base["services"]["backend"]["environment"]["DATABASE_URL"] = "postgresql://elsewhere"
    with pytest.raises(ReleaseError, match="topology"):
        check_db(base)


def test_high_risk_release_stops_before_mutating_services(tmp_path):
    import json

    manifest = tmp_path / "release.json"
    manifest.write_text(json.dumps({"risk": "high", "version": "1.1.0-gregorin.1", "source_commit": "a" * 40, "migration_revision": "abc123", "backend": "ghcr.io/agregorin/ourschool-backend@sha256:" + "a" * 64,
                                    "frontend": "ghcr.io/agregorin/ourschool-frontend@sha256:" + "b" * 64}))
    with pytest.raises(ReleaseError, match="rehearsal"):
        deploy({}, tmp_path, [], tmp_path / "env", tmp_path, manifest)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["release.json"]


def test_python38_main_cleans_up_lock_on_refusal(tmp_path, monkeypatch):
    import json
    import sys
    import utils.synology_release as helper

    (tmp_path / "docker-compose.yml").write_text("services: {}\n")
    (tmp_path / ".env").write_text("")
    state = tmp_path / "state"
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"directory": str(tmp_path), "project": "synthetic",
                                    "compose_files": ["docker-compose.yml"], "env_file": ".env",
                                    "state_directory": str(state)}))
    manifest = tmp_path / "release.json"
    manifest.write_text(json.dumps(dict(images("a"), risk="high", version="1.1.0-gregorin.1",
                                        source_commit="a" * 40, migration_revision="abc123")))
    monkeypatch.setattr(sys, "argv", ["helper", "--settings", str(settings), "deploy", str(manifest)])
    assert helper.main() == 1
    assert not (state / "release.lock").exists()


def images(digit):
    return {n: f"ghcr.io/agregorin/ourschool-{n}@sha256:" + digit * 64 for n in ("backend", "frontend")}


def test_compose_edit_preserves_unrelated_bytes_and_rejects_ambiguous_images():
    old, new = images("a"), images("b")
    original = ("services:\r\n  backend:\r\n    image: '" + old["backend"] + "' # keep\r\n"
                "    environment:\r\n      IMAGE: unchanged\r\n  frontend:\r\n    image: " + old["frontend"] + "\r\n"
                "    depends_on:\r\n      backend:\r\n        condition: service_healthy\r\n"
                "  db:\r\n    image: postgres:15\r\n").encode()
    result, found = replace_images(original, new)
    assert found == old
    assert result == original.replace(old["backend"].encode(), new["backend"].encode()).replace(old["frontend"].encode(), new["frontend"].encode())
    with pytest.raises(ReleaseError):
        replace_images(original.replace(b"    environment:", b"    image: bad\r\n    environment:"), new)


def test_rollback_validates_active_history_and_both_running_images():
    old, new = images("a"), images("b")
    record = {"created": "release-2", "status": "deployed", "previous": old, "images": new}
    validate_running(record, new, None, {"history": "release-2"})
    with pytest.raises(ReleaseError):
        validate_running(record, new, None, {"history": "release-3"})
    with pytest.raises(ReleaseError):
        validate_running(record, {"backend": old["backend"], "frontend": new["frontend"]}, None, {"history": "release-2"})
    mixed = {"backend": old["backend"], "frontend": new["frontend"]}
    validate_running(record, mixed, "release-2", None)
    with pytest.raises(ReleaseError):
        validate_running(record, mixed, "release-3", None)
    with pytest.raises(ReleaseError):
        validate_running(record, {"backend": images("c")["backend"], "frontend": new["frontend"]}, "release-2", None)


def test_rollback_requires_recorded_migration_revision():
    verify_revision({"status": "healthy", "migration_version": "abc123"}, "abc123")
    with pytest.raises(ReleaseError):
        verify_revision({"status": "healthy", "migration_version": "different"}, "abc123")
    with pytest.raises(ReleaseError):
        verify_revision({"status": "healthy", "migration_version": "abc123"}, None)


def test_synthetic_deploy_and_interrupted_mixed_rollback(tmp_path, monkeypatch):
    import json
    import utils.synology_release as helper

    old, new = images("a"), images("b")
    compose_file = tmp_path / "docker-compose.yml"
    original = ("services:\n  backend:\n    image: " + old["backend"] + "\n"
                "  frontend:\n    image: " + old["frontend"] + "\n  db:\n    image: postgres:15\n").encode()
    compose_file.write_bytes(original)
    os.chmod(compose_file, 0o644)
    metadata = helper.file_metadata(compose_file)
    env = tmp_path / ".env"
    env.write_text("SYNTHETIC=1\n")
    state = tmp_path / "state"
    state.mkdir()
    manifest = tmp_path / "release.json"
    manifest.write_text(json.dumps(dict(new, version="1.1.0-gregorin.1", source_commit="a" * 40,
                                        migration_revision="abc123", risk="routine")))
    settings = {"project": "synthetic", "image_compose_file": "docker-compose.yml"}
    running = dict(old)
    revision = ["abc123"]
    monkeypatch.setattr(helper, "live_images", lambda args: dict(running))
    monkeypatch.setattr(helper, "service_id", lambda args, name: name)
    monkeypatch.setattr(helper, "health", lambda args, name, expected, timeout: None if running[name] == expected else pytest.fail("wrong image"))

    def fake_config(args):
        path = args[args.index("-f") + 1]
        _, refs = replace_images(helper.Path(path).read_bytes(), new)
        return {"services": {"backend": {"image": refs["backend"], "environment": {}},
                             "frontend": {"image": refs["frontend"]}, "db": {"environment": {"POSTGRES_DB": "ourschool"}}}}

    def fake_run(args, *, output=None, input_file=None):
        if args[:3] == ["docker", "image", "inspect"]:
            return json.dumps([{"Config": {"Labels": {"org.opencontainers.image.source": "https://github.com/agregorin/ourschool",
                "org.opencontainers.image.revision": "a" * 40, "org.opencontainers.image.version": "v1.1.0-gregorin.1"}}}]).encode()
        if "curl" in args:
            return json.dumps({"status": "healthy", "migration_version": revision[0]}).encode()
        if "pg_dump" in " ".join(args):
            output.write(b"synthetic archive")
        if "psql" in " ".join(args):
            return b"40"
        if "up" in args:
            _, refs = replace_images(compose_file.read_bytes(), new)
            running[args[-1]] = refs[args[-1]]
        return b""

    monkeypatch.setattr(helper, "config", fake_config)
    monkeypatch.setattr(helper, "run", fake_run)
    helper.deploy(settings, tmp_path, [compose_file], env, state, manifest)
    assert helper.file_metadata(compose_file) == metadata
    folder = next(p for p in state.iterdir() if p.is_dir())
    assert replace_images(compose_file.read_bytes(), old)[1] == new
    assert running == new
    running["frontend"] = old["frontend"]
    (state / "needs-recovery").write_text(folder.name + "\n")
    revision[0] = "unexpected"
    with pytest.raises(ReleaseError, match="migration"):
        helper.rollback(settings, tmp_path, [compose_file], env, folder, True)
    assert running == {"backend": new["backend"], "frontend": old["frontend"]}
    assert replace_images(compose_file.read_bytes(), old)[1] == new
    revision[0] = "abc123"
    helper.rollback(settings, tmp_path, [compose_file], env, folder, True)
    assert helper.file_metadata(compose_file) == metadata
    assert running == old
    assert compose_file.read_bytes() == original
    with pytest.raises(ReleaseError):
        helper.rollback(settings, tmp_path, [compose_file], env, folder, True)
