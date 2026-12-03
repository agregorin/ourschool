# Operator-run Synology releases

This is an operator-run procedure, not an instruction for Codex to access production. The helper supports the existing pull-based Compose architecture with a **bundled PostgreSQL `db` service only**. External PostgreSQL, multiple database services, changed database connection settings, unpinned current images, missing health checks, and high-risk releases fail closed and require the manual release runbook. Python 3.8.15 or newer, Docker Compose v2, a POSIX filesystem, and SSH access are required on the operator's machine. The Product Owner accepted OS-006 with the documented validation limitations; review the complete configuration and release-specific gates before each deployment.

## One-time setup

The operator reports the helper is installed under `/root/ourschool-release` on GFORCE-DS, with settings mode `0600`. The existing project is `ourschool` at `/volume1/docker/ourschool`, using `docker-compose.yml` and `.env`; the configured history directory is `/volume1/ourschool-release-history`, root-owned and mode `0700`. The operator confirmed standard Linux permissions and passed the documented production preflight. Full end-to-end Synology deployment and rollback have not been rehearsed; the Product Owner accepted the isolated Docker rehearsal and Synology compatibility checks for OS-006. The helper preserves and checks Compose-file numeric owner, group and mode, and refuses replacement if it cannot; run as an account permitted to create a replacement with the existing ownership and group. Extended ACLs are not preserved or verified. Do not install the helper into a public share or commit settings, environment files, backups or history.

1. Choose the existing Compose project name, working directory, ordered Compose files and existing environment file. Do not change their project identity, database volume, credentials, reverse proxy or network. The current running frontend and backend must already use immutable `ghcr.io/agregorin/ourschool-*` or `ghcr.io/dgazr/ourschool-*` digest references. Establish these manually if necessary.
2. Use an encrypted, access-controlled directory outside the Git checkout and web root for history, backup archives and copies of Compose/environment files. The helper uses mode 0700 for its history directory and 0600 for its files; confirm Synology ACLs, encryption, disk capacity, retention and off-device backup separately. Encryption, retention and off-device coverage for the configured history directory remain outstanding under OS-007; restricted permissions and free space do not establish them. Confirm the required protected backup destination before future deployments. Database dumps and environment copies contain confidential information. Do not place them in source control, logs or a public image.
3. Put `ourschool-deploy.json` in a protected operator directory, substituting the actual project name and private state path. List the existing Compose files in their normal order. Both application `image:` fields must be direct literal digest references in `image_compose_file`; unsupported or ambiguous YAML fails closed. `state_directory` must be an absolute private path, outside the checkout. The environment file is passed to Compose but never printed. If experimenting with an older helper left `current-images.json` in the state directory, reconcile the running images and authoritative Compose file manually and archive that obsolete override before using this version.

```json
{
  "directory": "/volume1/docker/ourschool",
  "project": "ourschool",
  "compose_files": ["docker-compose.yml"],
  "image_compose_file": "docker-compose.yml",
  "env_file": ".env",
  "state_directory": "/volume1/ourschool-release-history",
  "health_timeout": 180
}
```

4. The owner has installed the release tag ruleset; see [validation evidence](os006-validation.md). For another repository or recovery, open **Settings → Rules → Rulesets → New ruleset → New tag ruleset**, import [release-tag-ruleset.json](release-tag-ruleset.json) if the UI offers import, or enter its settings: active enforcement, target `v*-gregorin.*`, restrict updates and deletions, block force pushes, no bypass actors, no creation restriction, and no fork syncing. Review inherited rules and bypasses, save, then reopen the ruleset and inspect coverage of existing matching tags. Verify denial of update/deletion using a disposable tag in a separately authorized test repository; do not alter a published release tag for a test. For an approved emergency, record the authorization and actor, temporarily change enforcement, then restore and re-verify it. The historical tag-protection exception is specific to v1.1.0-gregorin.1. Preserve the documented application-rehearsal waiver as recorded; do not infer a new waiver for later releases. Immutable image digests do not protect the corresponding source tag.

## Routine release

Before the single deploy command, the operator reviews and approves the release, source and image provenance, vulnerability and secret scans, migration compatibility, current Compose topology, free space, and any required JSON export. Quiesce writes and follow the chosen maintenance procedure so the PostgreSQL backup is a suitable recovery point. Confirm the encrypted backup destination and verify existing backups according to policy. A database dump is not an application JSON export. The tool's checksum and archive-table inspection establish basic integrity, **not** a verified restore.

Create a reviewed release manifest on the operator machine; the source commit is the exact full Git SHA, and both references are the approved immutable index or platform digests. Image labels are checked for consistency, not treated as proof of provenance. `risk` must be `routine`; schema or configuration changes, uncertain rollback compatibility, or other higher-risk releases use the separate process below.

```json
{
  "version": "1.1.0-gregorin.1",
  "source_commit": "1b1d2db3d517b7cdf72c6fd4d9bc591f23bea5a7",
  "migration_revision": "c7d8e9f0a1b2",
  "risk": "routine",
  "frontend": "ghcr.io/agregorin/ourschool-frontend@sha256:c3ffdd01ec3e2b1b1d15f4be48b1ddb73c0e080f1f596336db358b36b0dcfbfd",
  "backend": "ghcr.io/agregorin/ourschool-backend@sha256:9032f6ac26a9bda75d5fbf43ef1e536c540ebb47b5aa27a885d2815a5c903458"
}
```

From the directory containing the protected settings file, run:

```sh
python3 /path/to/reviewed/ourschool/utils/synology_release.py deploy /path/to/approved-release.json
```

The helper validates configuration and running images, requires the current and expected migration revisions to match, retains private copies of the configured Compose and environment files, pulls the reviewed images, backs up the bundled database, writes and rechecks a SHA-256 checksum, and checks that PostgreSQL can read the dump's table of contents. It atomically updates the two literal digests in the existing Compose file, then replaces backend and frontend individually without recreating the database, waits for Docker health, verifies the requested image references and checks backend database/migration health against the expected revision. Normal Container Manager and Compose operations therefore read the deployed image references from the same project file. Compose-file owner, group and Unix mode are checked before replacement; extended ACLs are not preserved. It prints the history directory; retain it for rollback. Do not run Container Manager operations or edit the project concurrently with the helper: its lock only coordinates helper invocations.

Inspect the release history and status, verify the application from the operator's browser (login, intended school data, source link and relevant workflows), then reopen writes. A successful health check is not proof of functional correctness. No credentials are deliberately printed, but container logs and Compose configuration can contain secrets; do not attach them to public reports.

If the command fails, keep writes stopped, inspect the private history and existing services, and do not repeatedly run deploy. A `needs-recovery` marker blocks another deployment after service replacement begins. A stale `release.lock` after a crash must be removed only after the operator verifies no other release command is running. A failed or interrupted run may leave one service on each version; use the recorded history and the rollback process after assessing database compatibility. The script does not automatically restore a database.

## Rollback

Assess schema compatibility, post-backup writes, potential data loss and the need for a database restore before proceeding. If the previous images are compatible with the current database, run:

```sh
python3 /path/to/reviewed/ourschool/utils/synology_release.py rollback /path/to/release-history/RELEASE_DIRECTORY --database-compatible
```

The flag is the operator's explicit compatibility decision. Routine rollback requires the selected history to be the active deployment and both running images to match it. An interrupted deployment marked `needs-recovery` can instead have either recorded image for each service, including a mixed pair; unrelated images and unrelated or stale history are rejected. The helper checks the backup and configuration hashes and the recorded migration revision before and after rollback, atomically restores the saved Compose file and previous images, and records the result. Both services must be running and the backend database health endpoint must be reachable; otherwise use the manual recovery procedure. It does **not** restore the database. If configuration changed, a migration is incompatible, or data is damaged, stop: use the protected saved configuration and verified PostgreSQL backup with the operator's topology-specific recovery procedure, accounting for writes since the backup. Never use `down -v` or rely on Alembic downgrade for data recovery.

## Higher-risk release

The helper rejects `risk: high`: before using a separately approved manual cutover, restore the actual intended backup in an isolated recovery environment, verify its checksum, database contents and representative application workflows using suitable images, and rehearse the rollback and any migration recovery. Document the results and Product Owner decision. Prior release-specific rehearsal waivers do not automatically apply to a new release. Preserve matching source, configuration and images and perform the normal release and post-deployment gates.
