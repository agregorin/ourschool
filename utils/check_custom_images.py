"""Validate approved image reference shape before rendering a custom deployment."""

import os
import re
import sys


def valid_reference(value: str, component: str) -> bool:
    return bool(
        re.fullmatch(
            rf"ghcr\.io/agregorin/ourschool-{component}@sha256:[a-f0-9]{{64}}",
            value,
        )
    )


def main() -> int:
    for component in ("backend", "frontend"):
        name = f"OURSCHOOL_{component.upper()}_IMAGE"
        if not valid_reference(os.environ.get(name, ""), component):
            print(f"{name} must be the approved {component} repository pinned by sha256 digest", file=sys.stderr)
            return 1
    print("Both image references use the expected repositories and digest format; verify the digests against approved release evidence.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
