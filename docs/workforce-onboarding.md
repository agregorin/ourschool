# AI Workforce onboarding and operations

OS-003 baseline: `gregorin` at `v1.1` / `07f449e`. Origin is `agregorin/ourschool`; upstream is `DGAzr/ourschool`. Never use production records or credentials for development. Production changes, pushes and image publication require explicit human approval.

## Architecture and checks

The backend is Python 3.11, FastAPI, SQLAlchemy, Alembic and PostgreSQL 15. The frontend is React, TypeScript and Vite, served by nginx, which proxies the API. Compose builds separate backend and frontend images. Backend startup applies migrations and seeds an empty database. The seed contains fictional users and public default credentials; isolate it from other networks.

CI (`.github/workflows/ci.yml`) runs backend Ruff, Black, Vulture, migrations and pytest against PostgreSQL; frontend typecheck, Vitest, ESLint, Knip and build; and both Docker builds plus a frontend PDF worker check. See README for native setup and commands. Use an isolated database for all tests.

## Isolated baseline

Use `.os003-compose.yml` with `.os003-empty.env`, an explicit project name and no production overrides. It creates a dedicated database volume and publishes only the frontend on loopback port 18473. The backend automatically seeds the empty database with synthetic data. Run `docker compose --project-name os003-synthetic --env-file .os003-empty.env -f .os003-compose.yml up --build -d`, then visit `http://127.0.0.1:18473`. This configuration is for local development only. It normalizes Windows CRLF in the backend startup script inside the container; the unmodified script failed on this checkout. To stop it use the same options with `down`; adding `-v` deletes that project's synthetic data. Never reuse this project name for production.

On 2 December 2026 both baseline images built locally. The synthetic database migrated to `c7d8e9f0a1b2`, seed startup completed, backend database health reported healthy, and the frontend returned HTTP 200. The first unmodified container startup failed on CRLF as described above. `npm ci` reported 14 audit findings (9 moderate, 4 high, 1 critical); they have not been investigated or remediated in this onboarding assignment. Production images and data were not inspected.

The frontend Vitest suite passed 285 tests in 54 files in the Node 22 builder image; React emitted `act(...)` warnings. The frontend production build, including TypeScript compilation, succeeded. The backend pytest suite completed with exit code 0 against a separate disposable PostgreSQL database; it skipped Compose-specific cases because Docker was unavailable inside the test container and emitted dependency deprecation warnings. The remaining feasible checks were run during review as described below.

The remaining feasible checks and audit investigation are recorded in [OS-003 review evidence](os003-review.md).

## License and source

The repository is AGPL-3.0-or-later; retain the license and copyright notices. Review `LICENSE`, especially sections 5, 6 and 13, before distribution or network deployment. Modified network deployments must prominently offer remote users the corresponding source for the running version under the license. Distribution has additional source and notice requirements. Preserve the exact deployed source, changes, build and installation/control scripts and applicable dependency information as corresponding source, and provide a durable, accessible source location with each deployment. Record the image digests and source revision together; do not assume a mutable tag proves correspondence. Arrange legal review where needed.

## Synchronization and releases

Fetch upstream deliberately, inspect tags and changes, and merge or otherwise integrate a selected upstream release into `gregorin` after reviewing conflicts, migrations, license notices and tests. Keep custom changes identifiable in Git; do not rewrite published history. `VERSION` is the runtime version source; follow `docs/releasing.md` for coordinated metadata, release checks and versioning. Build both images from the same recorded commit using the Dockerfiles and a versioned tag; record build arguments, platform, source revision and resulting immutable digests. Publishing requires approval.

Before an approved deployment, review `docs/deployment.md`, `docs/migrations.md` and `docs/backup-restore.md`. Record the current frontend and backend image digests, configuration and database migration revision; take a JSON export and a PostgreSQL backup, secure them, and verify restore in an isolated environment. Deploy matched images together, apply migrations through the normal startup, and check health and key workflows. Roll back by restoring the matching pre-upgrade database backup and prior image digests/configuration; do not rely on Alembic downgrade to recover data. The detailed commands depend on the actual deployment and database topology; obtain owner authorization before accessing it.

To check the current production images against upstream, have an authorized operator collect image repository, tag, immutable manifest and platform image digests, architecture, and any OCI source/revision labels without exposing credentials or records. Compare both image digests with the upstream registry's release manifests for the same platform and compare revision labels/provenance with the release tag and commit. Inspect the release workflow and attestations if available. Matching digests prove identical image content; a matching label or tag alone is only a claim. If provenance is missing or an image was rebuilt, correspondence remains unverified unless a reproducible build or other trustworthy evidence establishes it. No production inspection was performed under OS-003.
