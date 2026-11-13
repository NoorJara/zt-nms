"""Merge a synthetic overlay into a node recording: ``merge_overlay.py <recording> <overlay>``.

Overlay lines (``oid|type|value``) replace or add rows of the recording; the result is written back
sorted by numeric OID (snmpsim needs that). ``#`` lines are comments. LAB ONLY.
"""

import sys
from pathlib import Path


def key(line: str) -> tuple[int, ...]:
    return tuple(int(p) for p in line.split("|", 1)[0].split("."))


def main(recording: Path, overlay: Path) -> None:
    rows: dict[tuple[int, ...], str] = {}
    for line in recording.read_text(encoding="utf-8", errors="surrogateescape").splitlines():
        if line.strip():
            rows[key(line)] = line
    for line in overlay.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            rows[key(line)] = line
    recording.write_text(
        "\n".join(rows[k] for k in sorted(rows)) + "\n", encoding="utf-8", errors="surrogateescape"
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
