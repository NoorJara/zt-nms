#!/usr/bin/env python3
# ruff: noqa: E501, S603
"""Bring a link of the interconnected lab (zt-lab-topo) down or up, or show the state. LAB ONLY.

    uv run python lab/scripts/lab_link.py status
    uv run python lab/scripts/lab_link.py down L2
    uv run python lab/scripts/lab_link.py up L2

Both ends change at once: the SNMP ifOperStatus of the two ports and the LLDP neighbour each end shows
through its CLI. zt-nms notices at its next collection (state) and discovery (neighbours)."""

import shutil
import subprocess
import sys


def main(argv: list[str]) -> int:
    docker = shutil.which("docker") or "docker"
    done = subprocess.run(
        [docker, "exec", "zt-lab-topo", "zt-topo-link", *argv],
        capture_output=True,
        text=True,
        check=False,
    )
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    return done.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
