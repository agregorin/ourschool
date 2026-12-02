# OS-005 local security assessment — 2 December 2026

This assesses a local `1.1.0-gregorin.1` candidate, not a published image or production installation. The [subsequent BusyBox investigation](os005-busybox-investigation.md) supersedes the initial uncertainty below. Publication remains subject to the Product Owner's decision and the release gates in `custom-releases.md`; no risk acceptance is assumed.

## Remediation and dependency audit

- Pillow 12.3.0 is replaced by 13.0.0, the fixed version for the [PNG EXIF denial of service](https://github.com/advisories/GHSA-g4qv-2jxx-769h) and the other fixes in the [Pillow release notes](https://github.com/python-pillow/Pillow/blob/main/docs/releasenotes/13.0.0.rst). The affected `exif_transpose` path is used for permission-controlled school logo and shop images; JSON restore can also process shop images.
- React Router and React Router DOM are locked to 7.18.5. The high findings in 7.18.4 concerned framework deserialization and server-side route discovery, whereas this app uses a static client-side BrowserRouter. The security update removes those matches nevertheless.
- Development-only cross-spawn is locked to 7.1.2, addressing Windows batch command injection including the [additional 7.1.0 issue](https://github.com/moxystudio/node-cross-spawn/releases). It is not present in the nginx runtime image; untrusted arguments to Windows developer commands remain a general concern.
- The backend image's pip is updated from 26.2.1 to 26.3. Its vendored certifi, urllib3 and msgpack versions change from 2026.06.17, 2.7.0 and 1.1.2 to 2026.10.23, 2.8.0 and 1.2.4, respectively. The app's separately installed certifi is 2026.11.20.
- The frontend runtime performs `apk upgrade --no-cache` to include available Alpine security updates. Docker caching and mutable upstream tags mean operators must rebuild with fresh package metadata and scan the resulting immutable images for each release.

The fresh npm audit found 11 entries: nine moderate and two high, all development dependencies; `npm audit --omit=dev` reported zero. The high undici 8.11.2 is brought in by jsdom for tests; high zod 4.6.5 is used by ESLint React hooks and Knip. Neither ships in the nginx image. The nine moderate entries are minimatch and its lint-tool dependants: `@eslint/config-array`, `eslint`, `typescript-eslint`, `@typescript-eslint/eslint-plugin`, `parser`, `type-utils`, `typescript-estree`, and `utils`. Review targeted compatible fixes for these development tools separately; run tooling only on trusted inputs until addressed. No blanket audit fix was applied.

## Local image scans and dispositions

Docker Scout 1.27.0 scanned local linux/amd64 images on 2 December, filtered to high and critical; a successful scanner exit does not mean zero findings. Backend image `sha256:e8f0ac73f9e0f70a5424ade69283ab1b0c1f61d7cb9db0054aa639e7c5a74546` retained one high match, CVE-2025-47273: setuptools 70.3.0 identified via `pip/_vendor/bom.cdx.json`. The separately installed setuptools is 84.0.0. The older component belongs to pip's vendored installation tooling, not the application import or normal server request path; no runtime use of pip on attacker-supplied packages was identified. Keep installer inputs trusted and revisit when upstream pip updates its vendored setuptools. This is a reachability assessment, not a claim that vendored code is absent.

Frontend image `sha256:5ea5b5125eda0fc542d788216b7ff496a27c3b647c196b48aa98f1754b36d5fd` retained two high matches:

- CVE-2026-107891, musl 1.2.6-r3: [upstream](https://www.openwall.com/lists/musl/2026/10/21/1) says exploitation requires an application to compile an untrusted regular expression with libc `regcomp`. The nginx configuration contains fixed expressions; no route accepting a regex to compile was identified. This does not prove all indirect paths absent. Alpine did not offer Scout's 1.2.6-r6 fix in the checked repository. Recheck and update the base when available.
- CVE-2026-140044, BusyBox 1.37.0-r32: Scout listed a high finding and fix 1.38.0-r9. Subsequent [investigation](os005-busybox-investigation.md) found Alpine 3.24 identifies r32 as fixed, and the affected OpenRC service and BusyBox httpd applet are absent in the inspected candidate. Treat this as a likely scanner version-matching false positive for the examined image, subject to the documented verification conditions.

The earlier frontend scan reported nine high/critical findings. The package refresh removed Scout's zlib, OpenSSL and libxml2 matches, leaving the two above. The previous backend scan after Pillow remediation had seven high/critical matches, including pip's vendored certifi, urllib3 and msgpack; the pip update removed six. Scout's findings are package matches, not independent exploit demonstrations.

## Local verification

- The patched Pillow image passed 74 shop, logo, storage policy, JSON backup and restore regression tests against a dedicated disposable PostgreSQL database. After the pip change, 58 focused tests passed again against the final backend candidate. The suite reported existing deprecation warnings.
- `pip check` found no incompatible installed requirements. Both final Dockerfiles built for linux/amd64; the frontend build ran TypeScript and Vite, and `nginx -t` passed with a synthetic backend host mapping.
- The frontend suite passed 288 tests across 56 files with the updated lockfile, and ESLint passed; React `act` warnings were emitted. The suite used the image's build stage and synthetic test data.

## Release limitations and follow-up

The images above are local IDs built from the working tree, not registry digests; source changes and base tags are not immutable. Rebuild from the approved signed revision with fresh bases, verify the exact source-to-image correspondence, repeat dependency and full-severity image scans for both amd64 and arm64, inspect image contents for secrets, and retain evidence before publication. Hosted CI, public source/tag availability, production backup and verified restoration, Synology deployment, post-deployment checks and rollback remain separate release gates. No production data was used.
