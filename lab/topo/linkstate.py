#!/usr/bin/env python3
"""zt-linkstate <link-id> — what the SNMP simulator answers for ifOperStatus of a link's port:
``1`` (up) or ``2`` (down), from /state/links.json. Called by the snmpsim ``subprocess`` variation
for every read, so a link that goes down changes BOTH of its ends. LAB ONLY."""

import json
import sys
from pathlib import Path

try:
    state = json.loads(Path("/state/links.json").read_text(encoding="utf-8"))
except (OSError, ValueError):
    state = {}
sys.stdout.write("2" if state.get(sys.argv[1], "up") == "down" else "1")
