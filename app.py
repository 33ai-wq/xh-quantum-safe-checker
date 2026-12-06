#!/usr/bin/env python3
"""xh-quantum — XH Quantum-Safe Checker API.

FastAPI service that answers three questions about one public address: what script/account type is it,
is its public key already exposed on-chain, and what should the owner do about it. Prices live in
``pricing.json`` (editable without touching this file) and every paid route is gated by an x402 HTTP 402
challenge settled in USDC on Base through the existing XH Agents rail (treasury 0x6cb5…3ed0, CDP
facilitator, Base Builder Code extension).

Hard rules implemented here:
* A free, rate-limited UI check exists (10/hour/IP); the machine-readable routes are paid at the prices
  in ``pricing.json`` ($0.05 minimum per check).
* A chain read that fails is answered 502 "could not fetch data, try again" and is NEVER charged and
  NEVER turned into "safe".
* The user's address is never stored and never written to a log line; the usage table holds anonymous
  counters only (day, route, outcome, count).
* If the x402 gate cannot be built, the paid routes answer 503 — they are never served free.
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import pdf_report
import quantum_check as qc

BASE_DIR = Path(__file__).resolve().parent
PORT = int(os.environ.get("XH_QUANTUM_PORT", "8998"))
PRICING_FILE = Path(os.environ.get("XH_QUANTUM_PRICING", BASE_DIR / "pricing.json"))
STATIC_DIR = Path(os.environ.get("XH_QUANTUM_STATIC", BASE_DIR / "static"))
STATE_DIR = Path(os.environ.get("XH_QUANTUM_STATE", BASE_DIR / "state"))
DB_PATH = Path(os.environ.get("XH_QUANTUM_DB", STATE_DIR / "usage.db"))

SITE = os.environ.get("XH_QUANTUM_SITE", "https://quantum.xhagents.xyz")
TREASURY_BASE = os.environ.get("XH_TREASURY_BASE", "0x6cb53f00a586f7704e1f7121c2e397b579eb3ed0")
USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
X402_NETWORK = "eip155:8453"
FACILITATOR_URL = os.environ.get("X402_FACILITATOR_URL", "https://api.cdp.coinbase.com/platform/v2/x402")
CDP_HOST, CDP_BASE_PATH = "api.cdp.coinbase.com", "/platform/v2/x402"
CDP_ENV_FILE = os.environ.get("CDP_ENV_FILE", "/home/ubuntu/prpo_ai/cdp/.env.cdp")
BUILDER_CODE_APP = os.environ.get("XH_BUILDER_CODE", "bc_51mt5z15").strip()
ETHERSCAN_API_KEY = os.environ.get("ETHERSCAN_API_KEY", "").strip()
# ── one-off browser-buy test price (Boss, 6 Dec 2026) ────────────────────────────────────────────────
# The published price for the PDF report lives in pricing.json and is $3.99. For the controlled
# end-to-end browser test the owner wants the SAME route to charge $0.50 for the duration of the test.
# This override exists ONLY when the env var is set; it is logged loudly at startup and reported in
# /health and /api/pricing, so an override left on by accident is visible instead of silent.
TEST_PDF_PRICE = os.environ.get("XH_QUANTUM_PDF_TEST_PRICE", "").strip()
TEST_PDF_ROUTE_ID = "report-pdf"
CACHE_TTL_S = int(os.environ.get("XH_QUANTUM_CACHE_TTL", "60"))
FREE_PER_HOUR = int(os.environ.get("XH_QUANTUM_FREE_PER_HOUR", "10"))
MAX_BATCH = int(os.environ.get("XH_QUANTUM_MAX_BATCH", "50"))
BATCH_PAGE_CAP = int(os.environ.get("XH_QUANTUM_BATCH_PAGE_CAP", "4"))

logging.basicConfig(level=logging.INFO, format="[xh-quantum] %(levelname)s %(message)s")
log = logging.getLogger("xh-quantum")


# ── pricing ───────────────────────────────────────────────────────────────────
def load_pricing() -> dict:
    with open(PRICING_FILE, "r", encoding="utf-8") as fh:
        return json.load(fh)


PRICING = load_pricing()
ROUTES_PRICING = {r["path_key"]: r for r in PRICING["paid"]}
BATCH_KEY = "POST /api/batch"


# ── anonymous counters (never an address) ─────────────────────────────────────
_db_lock = threading.Lock()


def _db() -> sqlite3.Connection:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=5)
    con.execute("CREATE TABLE IF NOT EXISTS usage ("
                " day TEXT NOT NULL, endpoint TEXT NOT NULL, kind TEXT NOT NULL, n INTEGER NOT NULL,"
                " PRIMARY KEY (day, endpoint, kind))")
    return con


def count(endpoint: str, kind: str, amount: int = 1) -> None:
    """Anonymous counter: day + route + outcome. No address, no IP, no user agent."""
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        with _db_lock:
            con = _db()
            with con:
                con.execute("INSERT INTO usage(day, endpoint, kind, n) VALUES(?,?,?,?) "
                            "ON CONFLICT(day, endpoint, kind) DO UPDATE SET n = n + excluded.n",
                            (day, endpoint, kind, amount))
            con.close()
    except Exception as e:  # counters must never break a request
        log.warning("counter write failed: %s", e)


def counters(day: str | None = None) -> dict:
    day = day or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    con = _db()
    rows = con.execute("SELECT endpoint, kind, n FROM usage WHERE day = ? ORDER BY endpoint, kind",
                       (day,)).fetchall()
    con.close()
    out: dict[str, dict] = {}
    for endpoint, kind, n in rows:
        out.setdefault(endpoint, {})[kind] = n
    return {"day": day, "by_endpoint": out,
            "free_checks": sum(v.get("free_check", 0) for v in out.values()),
            "paid_served": sum(v.get("paid_served", 0) for v in out.values()),
            "challenges_402": sum(v.get("challenge_402", 0) for v in out.values())}


# ── cache + free rate limit ───────────────────────────────────────────────────
_cache: dict[str, tuple[float, dict]] = {}
_rates: dict[str, list[float]] = {}


def cache_get(address: str, key: str) -> dict | None:
    hit = _cache.get(f"{key}|{address}")
    if hit and (time.time() - hit[0]) < CACHE_TTL_S:
        return hit[1]
    return None


def cache_put(address: str, key: str, value: dict) -> None:
    if len(_cache) > 4000:                       # bounded: drop the oldest half
        for k in sorted(_cache, key=lambda k: _cache[k][0])[:2000]:
            _cache.pop(k, None)
    _cache[f"{key}|{address}"] = (time.time(), value)


def rate_ok(ip: str) -> tuple[bool, int]:
    now = time.time()
    hits = [t for t in _rates.get(ip, []) if now - t < 3600]
    if len(hits) >= FREE_PER_HOUR:
        _rates[ip] = hits
        return False, 0
    hits.append(now)
    _rates[ip] = hits
    if len(_rates) > 20000:
        for k in [k for k, v in _rates.items() if not v or now - v[-1] > 3600]:
            _rates.pop(k, None)
    return True, FREE_PER_HOUR - len(hits)


# ── x402 gate ─────────────────────────────────────────────────────────────────
PAID_PATHS = {r["path"] for r in PRICING["paid"]}
BATCH_N: contextvars.ContextVar[int] = contextvars.ContextVar("xh_quantum_batch_n", default=0)
GATE_OK = False
GATE_ERROR = ""


def _batch_price(_context=None) -> str:
    n = BATCH_N.get() or 1
    n = max(1, min(n, MAX_BATCH))
    unit = float(ROUTES_PRICING[BATCH_KEY]["price_usdc"])
    return f"${unit * n:.2f}"


def _price_of(key: str):
    if key == BATCH_KEY:
        return _batch_price
    row = ROUTES_PRICING[key]
    if TEST_PDF_PRICE and row.get("id") == TEST_PDF_ROUTE_ID:
        return f"${float(TEST_PDF_PRICE):.2f}"
    return f"${float(row['price_usdc']):.2f}"


def _test_price_note() -> dict:
    """What the override is doing, so it can never hide behind the published price."""
    if not TEST_PDF_PRICE:
        return {"active": False}
    return {"active": True, "route_id": TEST_PDF_ROUTE_ID, "effective_usdc": float(TEST_PDF_PRICE),
            "published_usdc": float(ROUTES_PRICING["GET /api/report/pdf"]["price_usdc"]),
            "note": "temporary override for a controlled browser-buy test; the published price stays as in pricing.json"}


def _cdp_credentials() -> dict:
    creds: dict[str, str] = {}
    try:
        with open(CDP_ENV_FILE, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    creds[k.strip()] = v.strip().strip('"').strip("'")
    except OSError as e:
        log.warning("cannot read CDP credentials (%s)", e)
    return creds


def _cdp_create_headers() -> dict:
    from cdp.auth import GetAuthHeadersOptions, get_auth_headers
    creds = _cdp_credentials()
    kid = creds.get("CDP_API_KEY_ID") or os.environ.get("CDP_API_KEY_ID", "")
    ksec = creds.get("CDP_API_KEY_PRIVATE_KEY") or os.environ.get("CDP_API_KEY_PRIVATE_KEY", "")

    def one(method: str, path: str) -> dict:
        return get_auth_headers(GetAuthHeadersOptions(
            api_key_id=kid, api_key_secret=ksec,
            request_method=method, request_host=CDP_HOST, request_path=path)) or {}

    return {"supported": one("GET", CDP_BASE_PATH + "/supported"),
            "verify": one("POST", CDP_BASE_PATH + "/verify"),
            "settle": one("POST", CDP_BASE_PATH + "/settle"),
            "bazaar": one("GET", CDP_BASE_PATH + "/discovery/resources")}


def builder_code_extension() -> dict:
    if not BUILDER_CODE_APP:
        return {}
    try:
        from x402.extensions.builder_code import BUILDER_CODE as _KEY, declare_builder_code_extension
        return {_KEY: declare_builder_code_extension(BUILDER_CODE_APP)}
    except Exception as e:  # attribution must never switch off the payment gate
        log.warning("builder-code extension off (%s: %s)", type(e).__name__, e)
        return {}


DESCRIPTIONS = {
    "GET /api/check": ("Check one public Bitcoin or EVM address and return its public-key exposure "
                       "status (AMAN/WASPADA/BAHAYA/TIDAK DAPAT DINILAI), the evidence behind it, the "
                       "balance and the fixed XH migration plan. Deterministic rules, no LLM."),
    "POST /api/batch": ("Check up to 50 public addresses in one call. Price is $0.05 per address: the "
                        "402 challenge quotes the total for the batch you posted."),
    "GET /api/migration-plan": ("Return the migration plan document for one public address together with "
                                "its exposure status: what to do, in three fixed steps."),
    "POST /api/report/pdf": ("Buy a per-wallet PDF report: the exposure result, the migration plan, the "
                             "not-checked list and the disclaimer, for one address."),
    "GET /api/report/pdf": ("Buy a per-wallet PDF report (GET form, address in the query string)."),
    "POST /api/report/batch-pdf": ("Buy a batch PDF report for up to 50 addresses, with a result summary "
                                   "and the migration plan."),
}
EXAMPLES = {
    "GET /api/check": {"address": "1BitcoinEaterAddressDontSendf59kuE"},
    "POST /api/batch": {"addresses": ["1BitcoinEaterAddressDontSendf59kuE",
                                      "0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045"]},
    "GET /api/migration-plan": {"address": "3GRrBhs8U2rf6G5cPHCuWQWhUQNC3cLi4J"},
    "POST /api/report/pdf": {"address": "34xp4vRoCGJym3xR7yCVPFHoCNxv4Twseo"},
    "GET /api/report/pdf": {"address": "34xp4vRoCGJym3xR7yCVPFHoCNxv4Twseo"},
    "POST /api/report/batch-pdf": {"addresses": ["1BitcoinEaterAddressDontSendf59kuE"]},
}
OUT_EXAMPLES = {
    "GET /api/check": {"address": "1BitcoinEaterAddressDontSendf59kuE", "network": "Bitcoin (mainnet)",
                       "type": "P2PKH", "status": "safe", "status_label": "AMAN", "balance": {"btc": 13.42}},
    "POST /api/batch": {"count": 2, "results": [{"status": "safe"}, {"status": "danger"}], "total_usdc": 0.10},
    "GET /api/migration-plan": {"status": "caution", "migration_plan": ["1.", "2.", "3."]},
    "POST /api/report/pdf": {"content_type": "application/pdf", "bytes": 41230},
    "GET /api/report/pdf": {"content_type": "application/pdf", "bytes": 41230},
    "POST /api/report/batch-pdf": {"content_type": "application/pdf", "addresses": 50},
}


def _build_gate():
    from x402 import x402ResourceServer
    from x402.extensions.bazaar import OutputConfig, declare_discovery_extension
    from x402.http import CreateHeadersAuthProvider, FacilitatorConfig, HTTPFacilitatorClient
    from x402.http.middleware.fastapi import payment_middleware
    from x402.mechanisms.evm.exact import register_exact_evm_server

    fac = HTTPFacilitatorClient(FacilitatorConfig(
        url=FACILITATOR_URL, auth_provider=CreateHeadersAuthProvider(_cdp_create_headers)))
    srv = x402ResourceServer(fac)
    register_exact_evm_server(srv, [X402_NETWORK])

    routes: dict[str, dict] = {}
    for row in PRICING["paid"]:
        key = row["path_key"]
        method, path = key.split(" ", 1)
        body_type = "json" if method in ("POST", "PUT", "PATCH") else None
        routes[key] = {
            "accepts": {"scheme": "exact", "payTo": TREASURY_BASE, "price": _price_of(key),
                        "network": X402_NETWORK},
            "resource": f"{SITE}{path}",
            "service_name": f"XH Quantum-Safe Checker - {row['id']}"[:32],
            "description": DESCRIPTIONS[key][:400],
            "mime_type": row.get("mime_type", "application/json"),
            "tags": ["x402", "base", "quantum", "security"][:5],
            "extensions": {**declare_discovery_extension(
                input=EXAMPLES[key], input_schema={"type": "object"}, body_type=body_type,
                output=OutputConfig(example=OUT_EXAMPLES[key])), **builder_code_extension()},
        }
    if len(routes) != len(PRICING["paid"]):
        raise RuntimeError(f"{len(routes)} of {len(PAID_PATHS)} paid routes configured")
    return routes, payment_middleware(routes, srv)


try:
    X402_ROUTES, GATE = _build_gate()
    GATE_OK = True
    log.info("x402 gate ON | facilitator=%s | %d paid routes -> %s",
             FACILITATOR_URL, len(X402_ROUTES), TREASURY_BASE)
    if TEST_PDF_PRICE:
        log.warning("!!! TEST PRICE ACTIVE: the PDF report is charging $%s instead of the published $%s "
                    "— remove XH_QUANTUM_PDF_TEST_PRICE to restore the published price",
                    TEST_PDF_PRICE, ROUTES_PRICING["GET /api/report/pdf"]["price_usdc"])
except Exception as e:  # fail CLOSED: paid routes must never fall open
    X402_ROUTES, GATE = {}, None
    GATE_ERROR = f"{type(e).__name__}: {e}"
    log.error("x402 gate FAILED to build (%s) - paid routes will answer 503", GATE_ERROR)


app = FastAPI(title="XH Quantum-Safe Checker", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST", "OPTIONS"],
                   allow_headers=["*"])

_paid_method_by_path = {k.split(" ", 1)[1]: k.split(" ", 1)[0].upper() for k in X402_ROUTES}
_declared_cache: dict[str, set] = {}


def _declared_methods_for(path: str) -> set:
    if not _declared_cache:
        for r in app.routes:
            p = getattr(r, "path", None)
            if p:
                _declared_cache.setdefault(p, set()).update(
                    {str(x).upper() for x in (getattr(r, "methods", None) or set())})
    return _declared_cache.get(path, set())


async def _count_batch(request: Request) -> int:
    try:
        raw = await request.body()
        data = json.loads(raw) if raw else {}
        if isinstance(data, dict) and isinstance(data.get("addresses"), list):
            return len(data["addresses"])
    except Exception:
        pass
    return 0


def _enrich_402(resp: Response, key: str) -> Response:
    """Repeat the readable terms into plain headers + a namespaced body block (never challenge-shaped)."""
    try:
        price = _price_of(key)
        price = price(None) if callable(price) else price
        resp.headers.setdefault("x-price-usdc", str(price).lstrip("$"))
        resp.headers.setdefault("x-pay-to", TREASURY_BASE)
        resp.headers.setdefault("x-network", X402_NETWORK)
        resp.headers.setdefault("x-asset-usdc", USDC_BASE)
        resp.headers.setdefault("x-pricing-url", f"{SITE}/api/pricing")
        raw = getattr(resp, "body", None)
        ctype = resp.headers.get("content-type", "")
        if isinstance(raw, (bytes, bytearray)) and ctype.startswith("application/json"):
            body = json.loads(raw or b"{}")
            if isinstance(body, dict) and "accepts" not in body and "x402Version" not in body:
                body["xh_agents"] = {
                    "note": ("the terms are in the PAYMENT-REQUIRED response header; this block repeats the "
                             "readable parts so a client that reads only the body can still judge the offer"),
                    "price_usdc": str(price).lstrip("$"), "pay_to": TREASURY_BASE, "network": X402_NETWORK,
                    "asset_usdc": USDC_BASE, "pricing_url": f"{SITE}/api/pricing",
                    "free_ui_check": f"{SITE}/api/free-check (10 checks/hour/IP)",
                    "how_to_pay": ("retry the same request with X-PAYMENT (or PAYMENT-SIGNATURE) built from the "
                                   "decoded PAYMENT-REQUIRED challenge"),
                }
                new = json.dumps(body).encode()
                resp.body = new
                resp.headers["content-length"] = str(len(new))
    except Exception as e:  # cosmetics must never break a challenge
        log.warning("402 enrichment skipped (%s: %s)", type(e).__name__, e)
    return resp


@app.middleware("http")
async def x402_gate(request: Request, call_next):
    path = request.url.path
    paid = _paid_method_by_path.get(path)
    key = None
    for k in X402_ROUTES:
        if k.split(" ", 1)[1] == path:
            key = k
            break

    if paid:
        if not GATE_OK:                     # fail closed, never serve a paid route free
            count(path, "gate_down")
            return JSONResponse({"error": "payment_gate_unavailable",
                                 "message": "The payment gate is unavailable; nothing was charged. Try later."},
                                status_code=503, headers={"x-no-charge": "true"})
        if path == "/api/batch":
            BATCH_N.set(await _count_batch(request))
        # non-declared verbs on a paid path get the 402 challenge instead of a 405 that reads as
        # "broken resource"; a request that carries payment is untouched, so only the declared verb settles.
        if (request.method.upper() not in ("OPTIONS", paid)
                and request.method.upper() not in _declared_methods_for(path)
                and not (request.headers.get("x-payment") or request.headers.get("payment-signature"))):
            request.scope["method"] = paid

    if not paid:
        return await call_next(request)

    had_payment = bool(request.headers.get("x-payment") or request.headers.get("payment-signature"))
    eff_method = str(request.scope.get("method", request.method)).upper()
    resp = await GATE(request, call_next)
    if resp.status_code == 402:
        count(path, "challenge_402")
        return _enrich_402(resp, key)
    if resp.status_code < 400 and not had_payment and eff_method == paid:
        # Only the DECLARED PAID VERB answering without a payment is a red flag. OPTIONS (CORS
        # preflight) and HEAD are not the paid verb — they carry no body, so a 200 there is normal
        # and must not be counted as a sale or as a leak.
        log.error("paid route %s answered %s with NO payment header", path, resp.status_code)
        count(path, "served_without_payment")
    return resp


# ── shared handling ───────────────────────────────────────────────────────────
def _error_response(e: Exception) -> Response:
    if isinstance(e, qc.InputError):
        return JSONResponse({"error": e.kind, "message": str(e), "hard_warning": e.hard_warning,
                             "charged": False}, status_code=400, headers={"x-no-charge": "true"})
    if isinstance(e, qc.UpstreamError):
        return JSONResponse({"error": "upstream_unavailable",
                             "message": "Could not fetch data from the chain source, please try again.",
                             "charged": False}, status_code=502, headers={"x-no-charge": "true"})
    log.exception("unexpected check failure: %s", e)
    return JSONResponse({"error": "internal", "message": "Unexpected failure; nothing was charged.",
                         "charged": False}, status_code=500, headers={"x-no-charge": "true"})


def _card(address: str, with_date: bool = True, max_pages: int | None = None) -> dict:
    ck = f"card{with_date}{max_pages}"
    hit = cache_get(address, ck)
    if hit is not None:
        return hit
    card = qc.build_card(address, with_exposure_date=with_date, etherscan_key=ETHERSCAN_API_KEY,
                         max_pages=max_pages)
    cache_put(address, ck, card)
    return card


def _address_of(request: Request, body: dict | None = None) -> str:
    a = request.query_params.get("address")
    if not a and body:
        a = body.get("address")
    return a or ""


# ── free routes ───────────────────────────────────────────────────────────────
@app.get("/health")
async def health():
    return {"status": "ok" if GATE_OK else "degraded", "service": "xh-quantum-safe-checker",
            "payment_gate": "on" if GATE_OK else "off", "gate_error": GATE_ERROR or None,
            "versions": {"checks": "1.0", "pricing": PRICING.get("updated")},
            "test_price_override": _test_price_note(),
            "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "free_ui_check": "/api/free-check", "pricing": "/api/pricing"}


@app.get("/api/pricing")
async def pricing():
    out = json.loads(json.dumps(PRICING))          # a copy: the file on disk is never rewritten
    if TEST_PDF_PRICE:
        for row in out["paid"]:
            if row.get("id") == TEST_PDF_ROUTE_ID:
                row["published_price_usdc"] = row["price_usdc"]
                row["price_usdc"] = float(TEST_PDF_PRICE)
        out["test_price_override"] = _test_price_note()
    return out


@app.get("/api/free-check")
async def free_check(request: Request):
    ip = (request.headers.get("x-real-ip") or request.headers.get("x-forwarded-for")
          or (request.client.host if request.client else "?"))
    ip = ip.split(",")[0].strip()
    address = _address_of(request)
    ok, remaining = rate_ok(ip)
    if not ok:
        count("/api/free-check", "free_blocked_rate")
        return JSONResponse({"error": "rate_limited",
                             "message": f"The free UI check is limited to {FREE_PER_HOUR} checks per hour per IP. "
                                        f"Use the paid API (/api/check, $0.05) if you need more."},
                            status_code=429, headers={"retry-after": "3600"})
    try:
        card = _card(address, with_date=False)
    except Exception as e:
        count("/api/free-check", "free_error")
        return _error_response(e)
    count("/api/free-check", "free_check")
    card.pop("address", None)        # the free tier does not echo the address back; nothing is stored
    card["notice"] = ("Free UI check (max 3 sentences of context, no exposure-date scan). The paid API adds the "
                      "machine-readable JSON, the exposure date and the migration-plan document.")
    card["remaining_free_this_hour"] = remaining
    return JSONResponse(card)


# ── paid routes ───────────────────────────────────────────────────────────────
@app.get("/api/check")
async def check(request: Request):
    try:
        card = _card(_address_of(request), with_date=True)
    except Exception as e:
        count("/api/check", "paid_error")
        return _error_response(e)
    count("/api/check", "paid_served")
    return JSONResponse(card)


@app.post("/api/batch")
async def batch(request: Request):
    try:
        body = await request.json()
    except Exception:
        count("/api/batch", "invalid_input")
        return JSONResponse({"error": "invalid_body", "message": "Body must be JSON: {\"addresses\": [\"…\"]}",
                             "charged": False}, status_code=400, headers={"x-no-charge": "true"})
    addresses = body.get("addresses") if isinstance(body, dict) else None
    if not isinstance(addresses, list) or not addresses:
        count("/api/batch", "invalid_input")
        return JSONResponse({"error": "invalid_body",
                             "message": "Provide {\"addresses\": [\"…\"]} with 1 to 50 entries; nothing was charged.",
                             "charged": False}, status_code=400, headers={"x-no-charge": "true"})
    if len(addresses) > MAX_BATCH:
        count("/api/batch", "invalid_input")
        return JSONResponse({"error": "batch_too_large",
                             "message": f"At most {MAX_BATCH} addresses per call; nothing was charged. "
                                        f"For a treasury/DAO audit use the quote button.",
                             "charged": False}, status_code=400, headers={"x-no-charge": "true"})
    if BATCH_N.get() != len(addresses):
        count("/api/batch", "invalid_input")
        return JSONResponse({"error": "count_mismatch",
                             "message": (f"The payment covers {BATCH_N.get()} addresses but the body has "
                                         f"{len(addresses)}. Post the same list you paid for; nothing was charged."),
                             "charged": False}, status_code=400, headers={"x-no-charge": "true"})
    results, errors = [], []
    for i, a in enumerate(addresses):
        try:
            c = _card(a, with_date=True, max_pages=BATCH_PAGE_CAP)
            c.pop("recommendation", None)
            c.pop("migration_plan", None)
            results.append(c)
        except qc.InputError as e:
            count("/api/batch", "invalid_input")
            return _error_response(e)
        except Exception as e:
            # a batch is all-or-nothing: one unreadable address must not make the buyer pay for
            # a partial answer, and settlement is cancelled on any status >= 400.
            count("/api/batch", "paid_error")
            return _error_response(e)
    if not results:
        count("/api/batch", "paid_error")
        return _error_response(qc.UpstreamError("no address could be read"))
    count("/api/batch", "paid_served")
    return JSONResponse({"count": len(results), "failed": len(errors),
                         "unit_price_usdc": ROUTES_PRICING[BATCH_KEY]["price_usdc"],
                         "total_usdc": round(len(addresses) * float(ROUTES_PRICING[BATCH_KEY]["price_usdc"]), 2),
                         "results": results, "errors": errors})


@app.get("/api/migration-plan")
async def migration_plan(request: Request):
    try:
        doc = qc.migration_plan_card(_address_of(request), etherscan_key=ETHERSCAN_API_KEY)
    except Exception as e:
        count("/api/migration-plan", "paid_error")
        return _error_response(e)
    count("/api/migration-plan", "paid_served")
    return JSONResponse(doc)


@app.post("/api/report/pdf")
async def report_pdf_post(request: Request):
    return await _report_pdf(request)


@app.get("/api/report/pdf")
async def report_pdf_get(request: Request):
    return await _report_pdf(request)


async def _report_pdf(request: Request) -> Response:
    body = {}
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:
            body = {}
    try:
        card = _card(_address_of(request, body), with_date=True)
        pdf = pdf_report.build_wallet_report(card)
    except Exception as e:
        count("/api/report/pdf", "paid_error")
        return _error_response(e)
    count("/api/report/pdf", "paid_served")
    name = "xh-quantum-report-" + datetime.now(timezone.utc).strftime("%Y%m%d") + ".pdf"
    return Response(content=pdf, media_type="application/pdf",
                    headers={"content-disposition": f'inline; filename="{name}"', "x-no-charge": "false"})


@app.post("/api/report/batch-pdf")
async def report_batch_pdf(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    addresses = body.get("addresses") if isinstance(body, dict) else None
    if not isinstance(addresses, list) or not addresses or len(addresses) > MAX_BATCH:
        count("/api/report/batch-pdf", "invalid_input")
        return JSONResponse({"error": "invalid_body",
                             "message": f"Provide {{\"addresses\": [\"…\"]}} with 1 to {MAX_BATCH} entries.",
                             "charged": False}, status_code=400, headers={"x-no-charge": "true"})
    cards = []
    for a in addresses:
        try:
            cards.append(_card(a, with_date=True, max_pages=BATCH_PAGE_CAP))
        except qc.InputError as e:
            count("/api/report/batch-pdf", "invalid_input")
            return _error_response(e)
        except qc.UpstreamError as e:
            count("/api/report/batch-pdf", "paid_error")
            return _error_response(e)
    batch_id = "xhqb-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    pdf = pdf_report.build_batch_report(cards, batch_id, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    count("/api/report/batch-pdf", "paid_served")
    return Response(content=pdf, media_type="application/pdf",
                    headers={"content-disposition": f'inline; filename="{batch_id}.pdf"'})


@app.get("/api/usage")
async def usage(request: Request):
    """Anonymous counters only (day, route, outcome, count) — no addresses."""
    return counters()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=PORT, log_level="info")
