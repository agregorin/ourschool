"""Release identity and publishing boundaries for the custom fork."""

import json
from pathlib import Path

import yaml
from utils.check_custom_images import valid_reference

ROOT = Path(__file__).resolve().parents[1]


def test_custom_release_versions_are_consistent():
    version = (ROOT / 'VERSION').read_text().strip()
    package = json.loads((ROOT / 'frontend/package.json').read_text())
    lock = json.loads((ROOT / 'frontend/package-lock.json').read_text())
    assert package['version'] == lock['version'] == lock['packages']['']['version'] == version


def test_publish_is_fork_only_tagged_and_ci_gated():
    workflow = yaml.load((ROOT / '.github/workflows/publish.yml').read_text(), Loader=yaml.BaseLoader)
    assert 'push' in workflow['on']
    assert 'branches' not in workflow['on']['push']
    assert workflow['on']['push']['tags'] == ['v*-gregorin.*']
    jobs = workflow['jobs']
    assert jobs['ci']['if'] == "github.repository == 'agregorin/ourschool'"
    assert jobs['publish']['if'] == "github.repository == 'agregorin/ourschool'"
    assert jobs['publish']['needs'] == 'ci'
    steps = jobs['publish']['steps']
    images = [s['with']['tags'] for s in steps if s.get('uses', '').startswith('docker/build-push-action@')]
    assert images == [
        'ghcr.io/agregorin/ourschool-backend:${{ github.ref_name }}',
        'ghcr.io/agregorin/ourschool-frontend:${{ github.ref_name }}',
    ]
    assert all(s['with']['push'] == 'true' for s in steps if s.get('uses', '').startswith('docker/build-push-action@'))


def test_custom_compose_override_only_changes_app_images():
    compose = yaml.load((ROOT / 'docker-compose.gregorin.yml').read_text(), Loader=yaml.BaseLoader)
    assert set(compose) == {'services'}
    assert compose['services'] == {
        'backend': {'image': '${OURSCHOOL_BACKEND_IMAGE:?Set the approved backend image by digest}'},
        'frontend': {'image': '${OURSCHOOL_FRONTEND_IMAGE:?Set the approved frontend image by digest}'},
    }


def test_preflight_accepts_only_the_expected_digest_pinned_repositories():
    assert valid_reference('ghcr.io/agregorin/ourschool-backend@sha256:' + 'a' * 64, 'backend')
    assert not valid_reference('ghcr.io/dgazr/ourschool-backend@sha256:' + 'a' * 64, 'backend')
    assert not valid_reference('ghcr.io/agregorin/ourschool-backend:v1.1.0-gregorin.1', 'backend')
    assert not valid_reference('ghcr.io/agregorin/ourschool-frontend@sha256:' + 'a' * 64, 'backend')
    assert not valid_reference('ghcr.io/agregorin/ourschool-backend@sha256:' + 'a' * 63, 'backend')
