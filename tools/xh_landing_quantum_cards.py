#!/usr/bin/env python3
"""Insert the three 'Live status' product cards into xhagents.xyz, and take out the two duplicate link spots.

Run with --dry first: it only asserts and prints.
    /usr/bin/python3 /home/ubuntu/xh-quantum/tools/xh_landing_quantum_cards.py --dry
    /usr/bin/python3 /home/ubuntu/xh-quantum/tools/xh_landing_quantum_cards.py
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from html.parser import HTMLParser
from pathlib import Path

DOCROOT = Path("/var/www/xhagents-www/index.html")
REPO_INDEX = Path("/home/ubuntu/xhagents-web/src/data/exhibition.js")

# ── 1. the hero "Try it" line (duplicate #1: it points at Ataraxia + Trading) ─────────────
A_HERO = """          <p class="hero-options">Try it: <a href="https://ataraxia.xhagents.xyz">Ataraxia — free breathing room</a> ·
            <a href="/trading/">Trading Assistant — 0.10 USDC per message</a></p>"""

# ── 2. the header "Ad · Exhibition Hall" strip (duplicate #2: the same two pages) ─────────
A_STRIP = ('<div class="ad-strip mono" data-astro-cid-3ef6ksr2> <div class="container ad-strip-row" '
           'data-astro-cid-3ef6ksr2> <span class="eyebrow" data-astro-cid-3ef6ksr2>Ad · Exhibition Hall</span> '
           '<a href="https://ataraxia.xhagents.xyz" data-astro-cid-3ef6ksr2>🧘 AtaraxiaSanctuary · Breath Visit →</a> '
           '<a href="/trading/" data-astro-cid-3ef6ksr2>🤖 AI Trading · Live signals · $0.1/msg · Trade →</a> '
           '</div> </div>')

# ── 3. anchor: where the new cards go (directly BELOW the "x402 Paid APIs" card) ────────────
A_NEXT = ('</article><article class="tier" data-astro-cid-mvrsuzvp> '
          '<span class="icon" aria-hidden="true" data-astro-cid-mvrsuzvp>🛠️</span> '
          '<h3 data-astro-cid-mvrsuzvp>Free Tools</h3>')

CID = 'data-astro-cid-mvrsuzvp'


def card(icon: str, title: str, desc: str, href: str, cta: str) -> str:
    return (f'<article class="tier" {CID}> <span class="icon" aria-hidden="true" {CID}>{icon}</span> '
            f'<h3 {CID}>{title}</h3> <p {CID}>{desc}</p> '
            f'<a class="btn" href="{href}" {CID}>{cta}</a> </article>')


CARDS = "".join([
    card("🧘", "Ataraxia — a quiet room on Base",
         "A calm room: breathing you can pace yourself, plus four 109-second ambient animations unlocked once "
         "in USDC on Base. No counters, no streaks, no token — just the room.",
         "https://ataraxia.xhagents.xyz", "Enter the room →"),
    card("🤖", "AI Trading Assistant — paid chat",
         "Market-aware answers about crypto assets, priced per message and settled in USDC on Base. Live prices "
         "are fetched at the moment of the request; two rails, one price: a browser wallet or an agent via x402.",
         "https://xhagents.xyz/trading/", "Ask it →"),
    card("⛛", "XH Quantum-Safe Checker — is your key exposed?",
         "Check one public Bitcoin or EVM address: is its public key already on-chain, what type is it, and what "
         "to do about it. A free browser check for humans; a machine-readable JSON answer and a PDF report over "
         "x402 for agents. Deterministic, no LLM.",
         "https://quantum.xhagents.xyz", "Run a check →"),
])

# dead CSS for the removed strip (specific to .ad-strip, nothing else uses them)
A_CSS = """  .ad-strip {
    border-bottom: 1px solid var(--border);
    background: rgba(5, 8, 16, 0.85);
  }
"""


class Balancer(HTMLParser):
    """Tag-balance checker: every opened tag must be closed (void elements ignored)."""

    VOID = {"br", "hr", "img", "input", "link", "meta", "source", "col", "area", "base", "embed"}
    TRACK = {"section", "div", "article", "ul", "li", "p", "style", "script", "svg", "span",
             "button", "a", "h1", "h2", "h3", "main", "header", "nav", "footer", "form", "textarea"}

    def __init__(self) -> None:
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
                self.bad.append(f"</{tag}> with stack tail {self.stack[-3:]}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--file", default=str(DOCROOT))
    a = ap.parse_args()

    path = Path(a.file)
    s = path.read_text(encoding="utf-8")
    print(f"file: {path} ({len(s)} chars)")

    checks = [("hero Try it line", A_HERO), ("ad strip", A_STRIP), ("free-tools anchor", A_NEXT)]
    for name, anchor in checks:
        n = s.count(anchor)
        print(f"  anchor {name!r}: {n} occurrences")
        if n != 1:
            print(f"ABORT: anchor {name!r} appears {n} times, expected exactly 1")
            return 1
    if 'href="https://quantum.xhagents.xyz"' in s:
        print("ABORT: the XH Quantum card is already present (re-run guard)")
        return 1
    css_n = s.count(A_CSS)
    print(f"  ad-strip CSS block: {css_n} occurrences (removed only if 1)")

    if a.dry:
        print("\nDRY RUN — no writes. Plan:")
        print("  1. delete the hero 'Try it' line")
        print("  2. delete the 'Ad · Exhibition Hall' strip" + (" (+ its dead CSS)" if css_n == 1 else ""))
        print("  3. insert 3 tier cards immediately after the 'x402 Paid APIs' card")
        print("\nNew cards:\n" + CARDS[:400] + " ...")
        return 0

    # rollback copy OUTSIDE the docroot: nginx serves every file in the docroot, so a *.bak.* left
    # beside the live file is reachable at https://xhagents.xyz/index.html.bak.<stamp> (skill rule)
    bdir = Path("/home/ubuntu/backups/docroot-baks-20261206")
    bdir.mkdir(parents=True, exist_ok=True)
    bkp = bdir / (path.name + ".bak." + __import__("datetime").datetime.now().strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(path, bkp)
    print(f"backup (outside docroot): {bkp}")
    s2 = s.replace(A_HERO, "").replace(A_STRIP, "")
    if css_n == 1:
        s2 = s2.replace(A_CSS, "")
    s2 = s2.replace(A_NEXT, CARDS + A_NEXT)
    if not s2.count(NEXT_MARK := 'href="https://quantum.xhagents.xyz"'):
        print("ABORT after edit: new card missing")
        return 1
    path.write_text(s2, encoding="utf-8")
    print(f"written: {path} ({len(s2)} chars, delta {len(s2)-len(s)})")

    b = Balancer()
    b.feed(s2)
    print("tag balance:", "OK" if not b.bad and not b.stack else f"PROBLEM stack={b.stack} bad={b.bad}")
    for frag, want in (("data-open-catalog", 1), ("Free Tools", 1), ("Publications", 1),
                       ("quantum.xhagents.xyz", 1), ("ataraxia.xhagents.xyz", 1), ("Ad · Exhibition Hall", 0),
                       ('class="hero-options"', 0)):
        got = s2.count(frag)
        print(f"  {frag!r}: {got} (expected {want}) {'OK' if got == want else 'MISMATCH'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
