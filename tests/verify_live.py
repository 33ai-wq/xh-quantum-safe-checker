#!/usr/bin/env python3
"""Live verification of the checker + the deployed site, written as evidence.

Run:  /home/ubuntu/prpo_ai/venv/bin/python tests/verify_live.py [--origin https://quantum.xhagents.xyz]

It does three things and saves one JSON evidence file:
 1. checks each curated test address through the real upstreams (Blockstream / Mempool + six EVM RPCs);
 2. hits the public origin: /health, /api/pricing, /api/free-check and the 402 challenges;
 3. prints a table and writes tests/evidence/verified-<date>.json (addresses are public data).
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import quantum_check as qc            # noqa: E402

ORIGIN = "https://quantum.xhagents.xyz"
EVIDENCE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "evidence")

TEST_ADDRESSES = [
    ("1BitcoinEaterAddressDontSendf59kuE", "AMAN with a balance (never spent: 5,898 deposits, 0 spends)"),
    ("34xp4vRoCGJym3xR7yCVPFHoCNxv4Twseo", "BAHAYA with a balance (reused address, 451 spent txos)"),
    ("3GRrBhs8U2rf6G5cPHCuWQWhUQNC3cLi4J", "WASPADA, balance 0 (spent everything)"),
    ("bc1p0qgmkuz3uqhzkz9j3utm6n5dkrsg3vmq3pn33grknxhk8dyxnecsuu29an", "Taproot edge case (key exposed by design)"),
    ("0xD77E432009Df8817de3aD45e221Aed3B2A73172A", "smart-contract account edge case -> TIDAK DAPAT DINILAI"),
    ("0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045", "EIP-7702 delegated EOA edge case -> assessed as an EOA"),
]


def http(url, method="GET", body=None, headers=None):
    req = urllib.request.Request(url, method=method, data=body,
                                 headers={"accept": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def main() -> int:
    origin = ORIGIN
    if "--origin" in sys.argv:
        origin = sys.argv[sys.argv.index("--origin") + 1]

    out = {"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "server_local_date": datetime.now().strftime("%Y-%m-%d"),
           "origin": origin, "addresses": [], "http": {}}

    print("=== 1. live checks (real upstreams) ===")
    for addr, note in TEST_ADDRESSES:
        t0 = time.time()
        try:
            card = qc.build_card(addr, with_exposure_date=True)
            print(f"{card['status_icon']} {card['status_label']:<18} {addr}\n"
                  f"    {card['type']:<26} balance={card['balance']}  exposure_date={card['exposure_date']}"
                  f"  ({time.time()-t0:.1f}s)  — {note}")
            out["addresses"].append({"address": addr, "expected_note": note, "card": card})
        except Exception as e:
            print(f"ERROR {addr}: {type(e).__name__}: {e}")
            out["addresses"].append({"address": addr, "expected_note": note, "error": f"{type(e).__name__}: {e}"})

    print("\n=== 2. public surface ===")
    probes = [
        ("GET /health", f"{origin}/health", "GET", None),
        ("GET /api/pricing", f"{origin}/api/pricing", "GET", None),
        ("GET /.well-known/x402", f"{origin}/.well-known/x402", "GET", None),
        ("GET /api/free-check", f"{origin}/api/free-check?address=1BitcoinEaterAddressDontSendf59kuE", "GET", None),
        ("GET /api/check (unpaid -> must be 402)", f"{origin}/api/check?address=34xp4vRoCGJym3xR7yCVPFHoCNxv4Twseo", "GET", None),
        ("POST /api/batch 3 (unpaid -> must be 402, total 0.15)",
         f"{origin}/api/batch", "POST", json.dumps({"addresses": [
             "1BitcoinEaterAddressDontSendf59kuE", "3GRrBhs8U2rf6G5cPHCuWQWhUQNC3cLi4J",
             "bc1p0qgmkuz3uqhzkz9j3utm6n5dkrsg3vmq3pn33grknxhk8dyxnecsuu29an"]}).encode()),
        ("GET /api/report/pdf (unpaid -> must be 402)",
         f"{origin}/api/report/pdf?address=34xp4vRoCGJym3xR7yCVPFHoCNxv4Twseo", "GET", None),
    ]
    for label, url, method, body in probes:
        hdrs = {"content-type": "application/json"} if body else {}
        code, rh, payload = http(url, method, body, hdrs)
        keep = {k: v for k, v in rh.items() if k.startswith(("x-price", "x-pay-to", "x-network",
                                                            "payment-required", "content-type"))}
        print(f"{code:<4} {label}")
        for k, v in keep.items():
            print(f"     {k}: {v[:80]}")
        out["http"][label] = {"status": code, "headers": keep,
                              "body_head": payload[:200].decode("utf-8", "replace")}

    os.makedirs(EVIDENCE_DIR, exist_ok=True)
    path = os.path.join(EVIDENCE_DIR, "verified-" + datetime.now().strftime("%Y%m%d") + ".json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1, ensure_ascii=False)
    print("\nevidence ->", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
