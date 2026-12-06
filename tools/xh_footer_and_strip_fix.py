#!/usr/bin/env python3
"""Footer cleanup + take the retired ad strip off the standalone pages.

Boss (6 Dec 2026):
  * footer line "XH Agents — Exhibition Hall Autonomous AI • Est. 2026 • <Open Source → github/prpo_ai>
    • Base & Solana Mainnet • x402 Native"  ->  "©2026 • XH Agents — Exhibition Hall Autonomous AI"
  * keep Knowledge Base / About / Privacy Policy / Terms of Service / Disclaimer
  * About / Privacy / Terms / Disclaimer (and the two other standalone pages that were cloned from them)
    still carried the "Ad · Exhibition Hall" strip the landing page had dropped -> remove it there too,
    so every internal page matches the landing page.

Every edit is anchored and asserted (exactly one match, or abort). Rollback copies go OUTSIDE the docroot.

    /usr/bin/python3 tools/xh_footer_and_strip_fix.py --dry
    /usr/bin/python3 tools/xh_footer_and_strip_fix.py [--dir /var/www/xhagents-www]
"""
from __future__ import annotations

import argparse
import datetime
import re
import shutil
import sys
from html.parser import HTMLParser
from pathlib import Path

CID = 'data-astro-cid-sz7xmlte'
OLD_P = (f'<p {CID}>\nXH Agents — Exhibition Hall Autonomous AI • Est. 2026 •\n'
         f'<a href="https://github.com/33ai-wq/prpo_ai" {CID}>Open Source</a> •\n'
         f'      Base &amp; Solana Mainnet • x402 Native\n</p>')
NEW_P = f'<p {CID}>©2026 • XH Agents — Exhibition Hall Autonomous AI</p>'

STRIP = ('<div class="ad-strip mono" data-astro-cid-3ef6ksr2> <div class="container ad-strip-row" '
         'data-astro-cid-3ef6ksr2> <span class="eyebrow" data-astro-cid-3ef6ksr2>Ad · Exhibition Hall</span> '
         '<a href="https://ataraxia.xhagents.xyz" data-astro-cid-3ef6ksr2>🧘 AtaraxiaSanctuary · Breath Visit →</a> '
         '<a href="/trading/" data-astro-cid-3ef6ksr2>🤖 AI Trading · Live signals · $0.1/msg · Trade →</a> '
         '</div> </div>')

FOOTER_NAV = re.compile(r'<nav class="footer-links"([^>]*)>(.*?)</nav>', re.S)
CANON_NAV = (f'<a href="/kb/">Knowledge Base</a> <a href="/about.html" {CID}>About</a>  '
             f'<a href="/privacy.html" {CID}>Privacy Policy</a> <a href="/terms.html" {CID}>Terms of Service</a> '
             f'<a href="/disclaimer.html" {CID}>Disclaimer</a>')
DEAD_CSS = [
    ".ad-strip[data-astro-cid-3ef6ksr2]{border-top:1px dashed var(--border);font-size:.8rem}",
    ".ad-strip-row[data-astro-cid-3ef6ksr2]{display:flex;gap:20px;align-items:center;padding:8px 24px;flex-wrap:wrap}",
    ".ad-strip-row[data-astro-cid-3ef6ksr2] a[data-astro-cid-3ef6ksr2]{text-decoration:none;color:var(--accent-pay)}",
]
FILES = ["index.html", "about.html", "privacy.html", "terms.html", "disclaimer.html", "reset.html", "why.html"]


class Balancer(HTMLParser):
    VOID = {"br", "hr", "img", "input", "link", "meta", "source", "col", "area", "base", "embed"}
    TRACK = {"section", "div", "article", "ul", "li", "p", "style", "script", "svg", "span", "button", "a",
             "h1", "h2", "h3", "main", "header", "nav", "footer", "form", "textarea"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.bad: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.TRACK and tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.TRACK and tag not in self.VOID:
            if self.stack and self.stack[-1] == tag:
                self.stack.pop()
            else:
                self.bad.append(tag)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--dir", default="/var/www/xhagents-www")
    a = ap.parse_args()
    root = Path(a.dir)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bdir = Path("/home/ubuntu/backups/docroot-baks-20261206")
    bdir.mkdir(parents=True, exist_ok=True)
    if not a.dry and (root / "index.html").exists():
        shutil.copy2(root / "index.html", bdir / f"index.html.bak.{stamp}.footer")

    rows = []
    for name in FILES:
        p = root / name
        if not p.exists():
            print(f"  {name}: MISSING — skipped")
            continue
        s = p.read_text(encoding="utf-8")
        n_p, n_strip, n_nav = s.count(OLD_P), s.count(STRIP), len(FOOTER_NAV.findall(s))
        if n_p != 1:
            print(f"ABORT {name}: footer <p> anchor appears {n_p} times")
            return 1
        if n_nav != 1:
            print(f"ABORT {name}: footer nav appears {n_nav} times")
            return 1
        if n_strip > 1:
            print(f"ABORT {name}: ad strip appears {n_strip} times")
            return 1
        if a.dry:
            rows.append((name, n_strip, s.count("Open Source"), len(s)))
            continue

        s2 = s.replace(OLD_P, NEW_P, 1)
        if n_strip == 1:
            s2 = s2.replace(STRIP, "", 1)
        s2 = FOOTER_NAV.sub(lambda m: f'<nav class="footer-links"{m.group(1)}>{CANON_NAV}</nav>', s2, count=1)
        for rule in DEAD_CSS:
            if s2.count(rule) == 1:
                s2 = s2.replace(rule, "", 1)
        b = Balancer()
        b.feed(s2)
        if b.bad or b.stack:
            print(f"ABORT {name}: tag balance broke (stack={b.stack} bad={b.bad})")
            return 1
        shutil.copy2(p, bdir / f"{name}.bak.{stamp}.footer") if name != "index.html" else None
        p.write_text(s2, encoding="utf-8")
        rows.append((name, n_strip, s2.count("Open Source"), len(s2)))

    print(f"{'file':16} {'strip removed':>13} {'Open Source left':>17} {'bytes':>7}")
    for name, strip, osrc, size in rows:
        flag = "OK" if osrc == 0 else "!!"
        print(f"{name:16} {str(bool(strip)):>13} {osrc:>12} {flag} {size:>7}")
    if not a.dry:
        print("\npost-edit grep across the docroot:")
        for pat in ("Ad · Exhibition Hall", "Est. 2026", "33ai-wq/prpo_ai", "Open Source", "ad-strip"):
            hits = [f.name for f in root.rglob("*") if f.is_file() and f.suffix in (".html", ".json", ".txt")
                    and pat in f.read_text(encoding="utf-8", errors="ignore")]
            print(f"  {pat!r}: {len(hits)} file(s) {hits}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
