"""Safety checks for the operator-run release helper; no production services."""

import pytest

from utils.synology_release import ReleaseError, check_db, deploy, pinned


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
