"""Normalise raw CI logs: strip ANSI colour codes, runner timestamps and carriage-return noise."""

import re

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
# GitHub Actions prefixes every line with an ISO timestamp: 2026-12-05T10:00:00.1234567Z
GH_TIMESTAMP_RE = re.compile(r"^﻿?\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z ?")


def clean_log(raw: str) -> list[str]:
    lines = []
    for line in raw.replace("\r\n", "\n").split("\n"):
        if "\r" in line:  # progress bars redraw with \r: keep only the final state
            line = line.rsplit("\r", 1)[-1]
        line = GH_TIMESTAMP_RE.sub("", line)
        line = ANSI_RE.sub("", line)
        lines.append(line.rstrip())
    while lines and not lines[-1]:
        lines.pop()
    return lines
