#!/usr/bin/env python3
"""Remove the now-dead CSS for the two blocks deleted today (hero options line + ad strip).

Each rule must appear exactly once; the edit aborts otherwise. Purely cosmetic but it makes the
removal provable by grep, which a reviewer can check.
"""
from __future__ import annotations

import datetime
import shutil
import sys
from pathlib import Path

PATH = Path("/var/www/xhagents-www/index.html")
DEAD = [
    ".hero-options{margin-top:18px;font-size:14px;color:var(--text-muted)}",
    ".hero-options a{color:var(--accent-live);text-decoration:none;border-bottom:1px solid rgba(79,209,197,.35)}",
    ".ad-strip[data-astro-cid-3ef6ksr2]{border-top:1px dashed var(--border);font-size:.8rem}",
    ".ad-strip-row[data-astro-cid-3ef6ksr2]{display:flex;gap:20px;align-items:center;padding:8px 24px;flex-wrap:wrap}",
    ".ad-strip-row[data-astro-cid-3ef6ksr2] a[data-astro-cid-3ef6ksr2]{text-decoration:none;color:var(--accent-pay)}",
]


def main() -> int:
    s = PATH.read_text(encoding="utf-8")
    for rule in DEAD:
        n = s.count(rule)
        print(f"  {rule[:60]!r}... -> {n} occurrence(s)")
        if n != 1:
            print("ABORT: expected exactly 1")
            return 1
    bdir = Path("/home/ubuntu/backups/docroot-baks-20261206")
    bdir.mkdir(parents=True, exist_ok=True)
    bkp = bdir / (PATH.name + ".bak." + datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + ".css")
    shutil.copy2(PATH, bkp)
    for rule in DEAD:
        s = s.replace(rule, "", 1)
    PATH.write_text(s, encoding="utf-8")
    print(f"backup: {bkp}\nwritten: {PATH} ({len(s)} chars)")
    live = PATH.read_text(encoding="utf-8")
    print("remaining 'ad-strip' hits:", live.count("ad-strip"), "| 'hero-options' hits:", live.count("hero-options"))
    print("css sanity — '--accent-live' still used:", live.count("--accent-live"), "times")
    return 0


if __name__ == "__main__":
    sys.exit(main())
