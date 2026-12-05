#!/usr/bin/env python3
"""pdf_report — a tiny, dependency-free PDF writer for the XH Quantum-Safe Checker reports.

Why not reportlab: the service runs on the existing XH Agents virtualenv, which does not carry a
PDF library, and a paid report must not add a dependency that can drift. This writer lays out
Helvetica text with real AFM widths, page breaks, rules and bullets, and emits a valid PDF 1.4 file
with a correct cross-reference table. It only writes ASCII (the report copy is English).
"""
from __future__ import annotations

A4_W, A4_H = 595.28, 841.89
MARGIN = 56.0

# AFM widths (units/1000) for ASCII 32..126
_W_REGULAR = (
    "278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 "
    "556 556 556 556 556 556 556 556 556 556 278 278 584 584 584 556 "
    "1015 667 667 722 722 667 611 778 722 278 500 667 556 833 722 778 "
    "667 778 722 667 611 722 667 944 667 667 611 278 278 278 469 556 "
    "333 556 556 500 556 556 278 556 556 222 500 556 222 833 556 556 "
    "556 556 333 500 556 556 500 722 500 500 500 334 260 334 584"
).split()
_W_BOLD = (
    "278 333 474 556 556 889 722 238 333 333 389 584 278 333 278 278 "
    "556 556 556 556 556 556 556 556 556 556 333 333 584 584 584 611 "
    "975 722 722 722 722 667 611 778 722 278 556 722 611 833 722 778 "
    "667 778 722 667 611 722 667 944 667 667 611 333 278 333 584 556 "
    "333 556 611 556 611 556 333 611 611 278 556 611 278 889 611 611 "
    "611 611 389 556 611 556 556 778 556 556 500 389 280 389 584"
).split()
_WIDGETS = {False: [int(x) for x in _W_REGULAR], True: [int(x) for x in _W_BOLD]}


def _escape(s: str) -> str:
    out = []
    for ch in s:
        o = ord(ch)
        if ch in "()\\":
            out.append("\\" + ch)
        elif 32 <= o <= 126:
            out.append(ch)
        else:
            out.append("?")  # the report copy is ASCII by design
    return "".join(out)


def _width(text: str, size: float, bold: bool) -> float:
    tbl = _WIDGETS[bold]
    return sum(tbl[ord(c) - 32] for c in text if 32 <= ord(c) <= 126) * size / 1000.0


class Report:
    """Minimal flowing-text PDF builder."""

    def __init__(self, title: str, footer: str = ""):
        self.title = title
        self.footer = footer
        self.pages: list[list[str]] = []
        self._new_page()

    # ── page/flow plumbing ────────────────────────────────────────────────────
    def _new_page(self) -> None:
        self.pages.append([])
        self.y = A4_H - MARGIN

    def _space(self, needed: float) -> None:
        if self.y - needed < MARGIN + 24:
            self._new_page()

    def _draw(self, text: str, size: float, bold: bool, x: float = MARGIN) -> None:
        font = "F2" if bold else "F1"
        self.pages[-1].append(f"BT /{font} {size:.2f} Tf {x:.2f} {self.y:.2f} Td ({_escape(text)}) Tj ET")

    # ── public layout primitives ──────────────────────────────────────────────
    def title_block(self, heading: str, sub: str) -> None:
        self._draw(heading, 20, True)
        self.y -= 26
        self._draw(sub, 10, False)
        self.y -= 10
        self.rule()
        self.space(8)

    def rule(self, width: float = 1.0, color: float = 0.75) -> None:
        y = self.y
        self.pages[-1].append(
            f"{color:.3f} G {width:.2f} w {MARGIN:.2f} {y:.2f} m {A4_W - MARGIN:.2f} {y:.2f} l S 0 G")

    def space(self, pts: float) -> None:
        self.y -= pts

    def h2(self, text: str) -> None:
        self._space(46)
        self.space(6)
        self._draw(text, 12.5, True)
        self.y -= 16
        self.rule(0.6, 0.55)
        self.y -= 12

    def para(self, text: str, size: float = 10.0, bold: bool = False, indent: float = 0.0) -> None:
        max_w = A4_W - 2 * MARGIN - indent
        words = text.split()
        line = ""
        for w in words:
            probe = (line + " " + w).strip()
            if _width(probe, size, bold) <= max_w:
                line = probe
            else:
                self._space(size + 4)
                self._draw(line, size, bold, MARGIN + indent)
                self.y -= size + 4
                line = w
        if line:
            self._space(size + 4)
            self._draw(line, size, bold, MARGIN + indent)
            self.y -= size + 4

    def bullet(self, text: str, size: float = 10.0) -> None:
        self._space(size + 5)
        self._draw("-", size, False)
        self.para(text, size=size, indent=16)

    def kv(self, key: str, value: str, size: float = 10.0) -> None:
        self._space(size + 5)
        self._draw(key, size, True, MARGIN)
        # value column starts at a fixed x so the table lines up
        max_w = A4_W - MARGIN - (MARGIN + 150)
        words = value.split()
        line = ""
        first = True
        for w in words:
            probe = (line + " " + w).strip()
            if _width(probe, size, False) <= max_w:
                line = probe
            else:
                if first:
                    self._draw(line, size, False, MARGIN + 150)
                    first = False
                else:
                    self._space(size + 4)
                    self._draw(line, size, False, MARGIN + 150)
                self.y -= size + 4
                line = w
        if line:
            if not first:
                self._space(size + 4)
            self._draw(line, size, False, MARGIN + 150)
        self.y -= size + 6

    # ── serialisation ─────────────────────────────────────────────────────────
    def to_pdf(self) -> bytes:
        n_pages = len(self.pages)
        objs: list[bytes] = []
        font1_obj, font2_obj = 3, 4
        kids = []
        streams: list[tuple[int, bytes]] = []
        for i, cmds in enumerate(self.pages):
            page_obj = 5 + 2 * i
            content_obj = 6 + 2 * i
            kids.append(f"{page_obj} 0 R".encode())
            body = ("\n".join(cmds) + "\n").encode()
            streams.append((content_obj, body))
        page_objs = [f"{5 + 2 * i} 0 R".encode() for i in range(n_pages)]

        # object 1: catalog, 2: pages, 3/4: fonts, 5..: pages + contents
        objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
        objs.append(b"<< /Type /Pages /Count " + str(n_pages).encode() +
                    b" /Kids [" + b" ".join(page_objs) + b"] >>")
        objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        for i in range(n_pages):
            page_obj = 5 + 2 * i
            content_obj = 6 + 2 * i
            objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] " % (A4_W, A4_H) +
                        b"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents " +
                        str(content_obj).encode() + b" 0 R >>")
            objs.append(b"<< /Length " + str(len(streams[i][1])).encode() + b" >>\nstream\n" +
                        streams[i][1] + b"endstream")

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for num, body in enumerate(objs, start=1):
            offsets.append(len(out))
            out += f"{num} 0 obj\n".encode() + body + b"\nendobj\n"
        # info object with the title
        info_num = len(objs) + 1
        offsets.append(len(out))
        out += f"{info_num} 0 obj\n<< /Title ({_escape(self.title)}) /Producer (XH Agents quantum-safe checker) >>\nendobj\n".encode()
        xref_at = len(out)
        n = info_num + 1
        out += f"xref\n0 {n}\n".encode()
        out += b"0000000000 65535 f \n"
        for off in offsets:
            out += f"{off:010d} 00000 n \n".encode()
        out += (f"trailer\n<< /Size {n} /Root 1 0 R /Info {info_num} 0 R >>\n"
                f"startxref\n{xref_at}\n%%EOF\n").encode()
        return bytes(out)


# ── the report itself ─────────────────────────────────────────────────────────
def build_wallet_report(card: dict) -> bytes:
    r = Report(f"XH Quantum-Safe Checker - {card['address']}")
    r.title_block("XH Quantum-Safe Checker",
                  "Public-key exposure report - quantum.xhagents.xyz - generated by XH Agents")
    r.kv("Address", card["address"])
    r.kv("Network", card["network"])
    r.kv("Script / account type", card["type"])
    r.kv("Status", f"{card['status_icon']} {card['status_label']} ({card['status']})")
    r.kv("Checked at (UTC)", card["checked_at"])
    r.kv("Balance", _balance_text(card["balance"]))
    if card.get("exposure_date"):
        r.kv("Public key exposed since", card["exposure_date"])
    r.h2("Why this status")
    r.para(card["reason"])
    for n in card.get("notes", []):
        r.bullet(n)
    r.para(card["framing"], size=9.5, bold=False)
    r.h2("What XH recommends")
    r.para(card["recommendation"])
    r.h2("Migration plan")
    for i, step in enumerate(card["migration_plan"], start=1):
        r.para(f"{i}. {step}", size=10.0)
        r.space(2)
    r.h2("What was NOT checked")
    for n in card.get("not_checked", []) or ["-"]:
        r.bullet(n)
    r.h2("Data source")
    for s in card.get("data_source", []):
        r.bullet(s)
    r.h2("Disclaimer")
    r.para(card["disclaimer"], size=9.5)
    r.para("Report produced by XH Agents - https://xhagents.xyz - price paid in USDC on Base "
           "through an x402 HTTP 402 challenge.", size=8.5)
    return r.to_pdf()


def build_batch_report(cards: list[dict], batch_id: str, checked_at: str) -> bytes:
    r = Report("XH Quantum-Safe Checker - batch report")
    r.title_block("XH Quantum-Safe Checker - batch report",
                  f"{len(cards)} addresses - quantum.xhagents.xyz - generated by XH Agents")
    r.kv("Batch reference", batch_id)
    r.kv("Checked at (UTC)", checked_at)
    counts: dict[str, int] = {}
    for c in cards:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    r.kv("Result summary", ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())))
    r.h2("Results")
    for i, c in enumerate(cards, start=1):
        r.para(f"{i}. {c['address']}", size=10.0, bold=True)
        r.kv("   Network / type", f"{c['network']} - {c['type']}")
        r.kv("   Status", f"{c['status_icon']} {c['status_label']}")
        r.kv("   Balance", _balance_text(c["balance"]))
        r.para(f"   {c['reason']}", size=9.5, indent=16)
        if c.get("status") in ("danger", "caution"):
            r.para("   " + c["recommendation"], size=9.5, indent=16)
        r.space(6)
    r.h2("Migration plan (applies to any address marked BAHAYA or WASPADA)")
    for i, step in enumerate(cards[0]["migration_plan"], start=1):
        r.para(f"{i}. {step}", size=10.0)
    r.h2("Disclaimer")
    r.para(cards[0]["disclaimer"], size=9.5)
    r.para("Report produced by XH Agents - https://xhagents.xyz - price paid in USDC on Base "
           "through an x402 HTTP 402 challenge.", size=8.5)
    return r.to_pdf()


def _balance_text(bal: dict) -> str:
    if "btc" in bal:
        return f"{bal['btc']} BTC"
    parts = [f"{p['amount']} {p['symbol']} ({p['chain']})" for p in bal.get("per_chain", []) if p["amount"]]
    total = bal.get("native", 0)
    return (f"native total {total}" if parts else f"native total {total} (all chains empty)") + \
           ("  |  " + ", ".join(parts) if parts else "")


if __name__ == "__main__":
    import json as _j
    import sys
    card = _j.loads(sys.stdin.read())
    sys.stdout.buffer.write(build_wallet_report(card))
