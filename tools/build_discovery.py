#!/usr/bin/env python3
"""build_discovery — generate /.well-known/x402 (and the agent card fragment) for quantum.xhagents.xyz.

Run after editing pricing.json so the discovery document never drifts from the live prices.
    /usr/bin/python3 tools/build_discovery.py           # write deploy files
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = "https://quantum.xhagents.xyz"
USDC = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
NETWORK = "eip155:8453"

RESOURCE_DESCRIPTIONS = {
    "GET /api/check": ("Public-key exposure check for one Bitcoin or EVM address: status, reason, balance, "
                       "exposure date and the fixed migration plan. Deterministic, no LLM."),
    "POST /api/batch": ("Public-key exposure check for up to 50 addresses in one call. USD 0.05 per address; "
                        "the 402 challenge quotes the total for the posted list."),
    "GET /api/migration-plan": "Migration-plan document for one address: what to do, in three fixed steps.",
    "POST /api/report/pdf": ("Per-wallet PDF report: exposure result, migration plan, not-checked list and "
                             "disclaimer, with the data date."),
    "GET /api/report/pdf": "Per-wallet PDF report (GET form, address in the query string).",
    "POST /api/report/batch-pdf": "Batch PDF report for up to 50 addresses, with a result summary.",
}


def entries(pricing: dict) -> list[dict]:
    out = []
    for row in pricing["paid"]:
        key = row["path_key"]
        amount = f"{float(row['price_usdc']):.2f}"
        atomic = str(int(round(float(row["price_usdc"]) * 1_000_000)))
        out.append({
            "resource": {"url": f"{SITE}{row['path']}", "description": RESOURCE_DESCRIPTIONS.get(key, row["label"]),
                         "mimeType": row.get("mime_type", "application/json")},
            "x402Version": 2,
            "method": row["method"],
            "price": {"mode": "fixed", "currency": "USD", "amount": amount},
            "network": NETWORK,
            "asset": "USDC",
            "accepts": [{
                "scheme": "exact", "network": NETWORK, "amount": atomic, "asset": USDC,
                "payTo": pricing["rules"]["pay_to"], "maxTimeoutSeconds": 300,
                "extra": {"name": "USD Coin", "version": "2"},
            }],
        })
    return out


def main() -> None:
    pricing = json.loads((ROOT / "pricing.json").read_text(encoding="utf-8"))
    doc = {
        "version": 1,
        "resources": [f"{SITE}{r['path']}" for r in pricing["paid"]],
        "entries": entries(pricing),
        "info": {
            "title": "XH Quantum-Safe Checker",
            "description": ("Public-key exposure checks for Bitcoin and EVM addresses, settled per call in USDC "
                            "on Base. Free rate-limited check in the browser; JSON and PDF reports over x402. "
                            "This measures public-key exposure, not whether a wallet is under attack."),
            "homepage": f"{SITE}/",
            "contact": {"name": "XH Agents", "url": "https://xhagents.xyz"},
            "networks": [NETWORK],
            "asset": "USDC on Base (eip155:8453)",
            "price_range_usd": {"min": "0.05", "max": "14.99"},
            "free": {"endpoint": f"{SITE}/api/free-check", "rate_limit_per_hour_ip": 10},
            "pricing_document": f"{SITE}/api/pricing",
            "update_date": pricing["updated"],
        },
        "instructions": ("Unpaid requests receive HTTP 402 with the challenge in the PAYMENT-REQUIRED header "
                         "and a readable xh_agents block in the body. Prices: GET /api/check $0.05, "
                         "POST /api/batch $0.05 per address, GET /api/migration-plan $0.10, PDF reports $3.99 "
                         "and $14.99. Nothing is charged when a chain read fails (502)."),
    }
    out = ROOT / "deploy" / "well-known-x402.json"
    out.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("wrote", out, len(doc["entries"]), "entries")


if __name__ == "__main__":
    main()
