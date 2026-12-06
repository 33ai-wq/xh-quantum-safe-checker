#!/usr/bin/env python3
"""Publications card: drop the Ataraxia and Trading Assistant entries — both now live on the x402 card.

Anchored on the visible label inside the Publications list, so no whitespace transcribing is needed.
    /usr/bin/python3 tools/xh_landing_publications_trim.py --dry
    /usr/bin/python3 tools/xh_landing_publications_trim.py
"""
from __future__ import annotations

import argparse
import datetime
import re
import shutil
import sys
from pathlib import Path

DOCROOT = Path("/var/www/xhagents-www/index.html")
LABELS = ["Ataraxia — a quiet room on Base", "Trading Assistant — pay-per-message AI"]
ENTRY = re.compile(r'<li data-astro-cid-mvrsuzvp><a href="[^"]+">\s*LABEL\s*</a>\s*'
                   r'<span class="pub-note">.*?</span></li>\s*\n\s*')
PUB_START = re.compile(r'<h3 data-astro-cid-mvrsuzvp>Publications</h3>')
PUB_END = re.compile(r'</ul>', re.S)


def scope_bounds(s: str) -> tuple[int, int]:
    m = PUB_START.search(s)
    if not m:
        raise SystemExit("ABORT: Publications heading not found")
    end = PUB_END.search(s, m.end())
    if not end:
        raise SystemExit("ABORT: Publications list end not found")
    return m.end(), end.end()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--file", default=str(DOCROOT))
    a = ap.parse_args()
    path = Path(a.file)
    s = path.read_text(encoding="utf-8")
    lo, hi = scope_bounds(s)
    scope = s[lo:hi]
    print(f"file {path} ({len(s)} chars) | Publications scope {len(scope)} chars, "
          f"{scope.count('<li data-astro-cid-mvrsuzvp>')} entries")

    removed = []
    for label in LABELS:
        rx = re.compile(ENTRY.pattern.replace("LABEL", re.escape(label), 1), re.S)
        hits = rx.findall(scope)
        print(f"  {label!r}: {len(hits)} match(es), {len(rx.findall(scope))} in scope")
        if len(hits) != 1:
            print("ABORT: expected exactly 1 match")
            return 1
        removed.append(rx)
    if a.dry:
        print("\nDRY RUN — would remove both entries, leaving "
              f"{scope.count('<li data-astro-cid-mvrsuzvp>') - 2} Publications entries")
        return 0

    bdir = Path("/home/ubuntu/backups/docroot-baks-20261206")
    bdir.mkdir(parents=True, exist_ok=True)
    bkp = bdir / (path.name + ".bak." + datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(path, bkp)
    print(f"backup (outside docroot): {bkp}")

    for rx in removed:
        scope = rx.sub("", scope, count=1)
        s = s[:lo] + scope + s[hi:]
        hi = lo + len(scope)
    path.write_text(s, encoding="utf-8")
    print(f"written: {path} ({len(s)} chars)")

    post = s[scope_bounds(s)[0]:scope_bounds(s)[1]]
    print("remaining Publications entries:", post.count('<li data-astro-cid-mvrsuzvp>'))
    print("remaining labels:", re.findall(r'>([^<>]+)</a>', post))
    for frag in ("ataraxia.xhagents.xyz", "xhagents.xyz/trading/"):
        print(f"  inside Publications: {post.count(frag)} (want 0) | still on the page: {s.count(frag)} (want >=1)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
