# Operator-run Synology releases

This is a proposed lightweight procedure for review, not an instruction for Codex to access production. The helper supports the existing pull-based Compose architecture with a **bundled PostgreSQL `db` service only**. External PostgreSQL, multiple database services, changed database connection settings, unpinned current images, missing health checks, and high-risk releases fail closed and require the manual release runbook. Python 3.9+, Docker Compose v2, and SSH access are required on the operator's machine. Test on the actual Synology and review the complete Compose configuration before adoption.

## One-time setup

1. Choose the existing Compose project name, working directory, ordered Compose files and existing environment file. Do not change their project identity, database volume, credentials, reverse proxy or network. The current running frontend and backend must already use immutable `ghcr.io/agregorin/ourschool-*` or `ghcr.io/dgazr/ourschool-*` digest references. Establish these manually if necessary.
2. Create an encrypted, access-controlled directory outside the Git checkout and web root for history, backup archives and copies of Compose/environment files. The helper uses mode 0700 for its history directory and 0600 for its files; confirm Synology ACLs, encryption, disk capacity, retention and off-device backup separately. Database dumps and environment copies contain confidential information. Do not place them in source control, logs or a public image.
3. Put `ourschool-deploy.json` in a protected operator directory, substituting actual paths. The ordered `compose_files` must include all existing production overrides, including the approved image override if in use; do not include the helper's generated `current-images.json` in this list. `state_directory` must be an absolute private path, outside the checkout. The environment file is passed to Compose but never printed.

```json
{
  "directory": "/volume1/docker/ourschool",
  "project": "ourschool",
  "compose_files": ["docker-compose.ghcr.yml"],
  "env_file": ".env",
  "state_directory": "/volume1/private/ourschool-release-history",
  "health_timeout": 180
}
```

4. Have the repository owner apply and review [release-tag-ruleset.json](release-tag-ruleset.json) in the fork's GitHub repository settings as a tag ruleset. It proposes update and deletion restrictions for `v*-gregorin.*`, with no bypass actors; creation is left available to authorized publishers. Verify effective rules and any organization-level bypasses using GitHub's rule insights or a disposable test tag in a separately authorized test repository. The owner can temporarily disable the rule for a separately approved emergency, record why and by whom, then restore and re-verify protection. **This file does not install or prove the live rule.** The accepted tag-protection exception is specific to v1.1.0-gregorin.1. Preserve the documented application-rehearsal waiver as recorded; do not infer a new waiver for later releases. Immutable image digests do not protect the corresponding source tag.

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

The helper validates configuration and running images, requires the current and expected migration revisions to match, retains private copies of the configured Compose and environment files, pulls the reviewed images, backs up the bundled database, writes and rechecks a SHA-256 checksum, and checks that PostgreSQL can read the dump's table of contents. It then replaces backend and frontend individually without recreating the database, waits for Docker health, verifies the requested image references and checks backend database/migration health against the expected revision. It prints the history directory; retain it for rollback. The generated `current-images.json` under the state directory must be appended last to future manual Compose commands, or a later `compose up` could restore older image settings. The helper includes it automatically on the next deploy.

Inspect the release history and status, verify the application from the operator's browser (login, intended school data, source link and relevant workflows), then reopen writes. A successful health check is not proof of functional correctness. No credentials are deliberately printed, but container logs and Compose configuration can contain secrets; do not attach them to public reports.

If the command fails, keep writes stopped, inspect the private history and existing services, and do not repeatedly run deploy. A `needs-recovery` marker blocks another deployment after service replacement begins. A stale `release.lock` after a crash must be removed only after the operator verifies no other release command is running. A failed or interrupted run may leave one service on each version; use the recorded history and the rollback process after assessing database compatibility. The script does not automatically restore a database.

## Rollback

Assess schema compatibility, post-backup writes, potential data loss and the need for a database restore before proceeding. If the previous images are compatible with the current database, run:

```sh
python3 /path/to/reviewed/ourschool/utils/synology_release.py rollback /path/to/release-history/RELEASE_DIRECTORY --database-compatible
```

The flag is the operator's explicit compatibility decision. The helper checks the recorded backup checksum and that the configured files have not changed, restores the two previous image digests, checks service and database health, and records the rollback. It does **not** restore the database. If configuration changed, a migration is incompatible, or data is damaged, stop: use the protected saved configuration and verified PostgreSQL backup with the operator's topology-specific recovery procedure, accounting for writes since the backup. Never use `down -v` or rely on Alembic downgrade for data recovery.

## Higher-risk release

The helper rejects `risk: high`: before using a separately approved manual cutover, restore the actual intended backup in an isolated recovery environment, verify its checksum, database contents and representative application workflows using suitable images, and rehearse the rollback and any migration recovery. Document the results and Product Owner decision. Prior release-specific rehearsal waivers do not automatically apply to a new release. Preserve matching source, configuration and images and perform the normal release and post-deployment gates.
