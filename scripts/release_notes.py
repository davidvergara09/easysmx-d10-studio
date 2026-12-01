"""Print the CHANGELOG.md section for a version (used as GitHub Release notes).

    python scripts/release_notes.py 1.1.2 release_notes.md   # writes UTF-8 file
    python scripts/release_notes.py 1.1.2                    # prints to stdout

Exits with an error if the version has no `## [X.Y.Z]` section, so a release cannot be
published without changelog notes.
"""

from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
CHANGELOG = ROOT / "CHANGELOG.md"


def extract_section(changelog_text: str, version: str) -> str:
    version = version.lstrip("v")
    pattern = rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|^\[[^\]]+\]: |\Z)"
    m = re.search(pattern, changelog_text, re.S | re.M)
    if not m or not m.group(1).strip():
        raise ValueError(f"CHANGELOG.md has no notes for version {version}")
    return m.group(1).strip() + "\n"


def main(argv: list[str]) -> int:
    if len(argv) not in (1, 2):
        print("usage: release_notes.py VERSION [OUTPUT_FILE]", file=sys.stderr)
        return 2
    try:
        notes = extract_section(CHANGELOG.read_text(encoding="utf-8"), argv[0])
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    if len(argv) == 2:
        # Write the file ourselves: shell redirection on Windows may re-encode non-ASCII text.
        pathlib.Path(argv[1]).write_text(notes, encoding="utf-8")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdout.write(notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
