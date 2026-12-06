#!/usr/bin/env python3
"""e2e_browser_buy.py — controlled end-to-end test of the browser buy flow, with REAL money on Base.

What it is: a local stand-in for two things a browser test cannot otherwise have —
  1. a WALLET: `POST /sign` acts as the wallet's signer. It refuses anything that is not an EIP-3009
     TransferWithAuthorization on Base USDC to OUR treasury, and refuses any value above --cap-usdc
     (default 1.00), so this harness can never be used to sign a big payment. It never prints the key.
  2. the ORIGIN: the page is served from 127.0.0.1 and every `/api/*` call is proxied to the LIVE
     service, so the browser talks to the real route with the real x402 challenge and the real CDP
     facilitator while the page origin stays http (no mixed content, no CORS surprises).

The product itself never sees a key: only this test process reads the mode-600 test key, exactly as a
wallet would.

    /home/ubuntu/prpo_ai/venv/bin/python tests/e2e_browser_buy.py --port 9055
"""
from __future__ import annotations

import argparse
import http.server
import json
import os
import socketserver
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIVE = "https://quantum.xhagents.xyz"
USDC = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
TREASURY = "0x6cb53f00a586f7704e1f7121c2e397b579eb3ed0"
KEY_FILE = os.environ.get("XH_TEST_KEY_FILE", "/home/ubuntu/prpo_ai/keys/test_buyer.key")
CAP_USDC = 1.0
AUTH_TYPES = [
    {"name": "from", "type": "address"}, {"name": "to", "type": "address"},
    {"name": "value", "type": "uint256"}, {"name": "validAfter", "type": "uint256"},
    {"name": "validBefore", "type": "uint256"}, {"name": "nonce", "type": "bytes32"}]


def sign_typed(data: dict, cap_usdc: float) -> str:
    from eth_account import Account
    from eth_account.messages import encode_typed_data

    td = data.get("typedData")
    if not isinstance(td, dict):
        raise ValueError("typedData missing")
    dom, types, pt, msg = td.get("domain") or {}, td.get("types") or {}, td.get("primaryType"), td.get("message") or {}
    if pt != "TransferWithAuthorization":
        raise ValueError("refused: primaryType is not TransferWithAuthorization")
    if str(types.get("TransferWithAuthorization")) != str(AUTH_TYPES):
        raise ValueError("refused: unexpected TransferWithAuthorization fields")
    if dom.get("verifyingContract", "").lower() != USDC.lower() or int(dom.get("chainId", 0)) != 8453:
        raise ValueError("refused: domain is not Base USDC")
    if str(msg.get("to", "")).lower() != TREASURY.lower():
        raise ValueError("refused: payTo is not our treasury")
    value = int(msg.get("value", 0))
    if value <= 0 or value > int(cap_usdc * 1_000_000):
        raise ValueError(f"refused: value {value} outside 0..{int(cap_usdc * 1_000_000)} atomic USDC")
    account = Account.from_key(open(KEY_FILE).read().strip())
    if str(msg.get("from", "")).lower() != account.address.lower():
        raise ValueError("refused: the wallet asked to sign from a different address")
    sig = account.sign_message(encode_typed_data(full_message={
        "types": {"EIP712Domain": [{"name": "name", "type": "string"}, {"name": "version", "type": "string"},
                                   {"name": "chainId", "type": "uint256"},
                                   {"name": "verifyingContract", "type": "address"}],
                  **{k: v for k, v in types.items()}},
        "primaryType": pt, "domain": dom, "message": msg}))
    # the facilitator's v2 schema requires a 0x-prefixed signature; eth_account's HexBytes does not always
    # print one, and a bare hex string is rejected with a misleading "discriminator" error.
    out = sig.signature.hex() if not str(sig.signature).startswith("0x") else str(sig.signature)
    return out if out.startswith("0x") else "0x" + out


class Handler(http.server.BaseHTTPRequestHandler):
    cap_usdc = CAP_USDC
    log: list[str] = []

    def log_message(self, *a):          # keep the console quiet; the assertions print what matters
        pass

    def _note(self, line: str):
        Handler.log.append(line)
        print(line, flush=True)
        try:
            with open("/tmp/e2e-harness.log", "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("content-type", ctype)
        self.send_header("access-control-allow-origin", "*")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self._send(204, b"", "text/plain")

    def do_GET(self):
        if self.path.startswith("/api/"):
            return self.proxy("GET")
        if self.path in ("/", "/index.html"):
            body = open(os.path.join(REPO, "static", "index.html"), "rb").read()
            return self._send(200, body, "text/html; charset=utf-8")
        if self.path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")
        return self._send(404, b"not found", "text/plain")

    def do_POST(self):
        if self.path == "/sign":
            raw = self.rfile.read(int(self.headers.get("content-length") or 0))
            try:
                data = json.loads(raw or b"{}")
                sig = sign_typed(data, self.cap_usdc)
                self._note("SIGNED " + json.dumps({k: data["typedData"]["message"][k] for k in
                                                   ("to", "value", "validBefore")}))
                return self._send(200, json.dumps({"signature": sig}).encode(), "application/json")
            except Exception as e:  # noqa: BLE001
                self._note("REFUSED " + f"{type(e).__name__}: {e}")
                return self._send(400, json.dumps({"error": f"{type(e).__name__}: {e}"}).encode(),
                                  "application/json")
        if self.path.startswith("/api/"):
            return self.proxy("POST")
        return self._send(404, b"not found", "text/plain")

    def proxy(self, method: str):
        url = LIVE + self.path
        body = self.rfile.read(int(self.headers.get("content-length") or 0)) if method == "POST" else None
        hdrs = {"accept": self.headers.get("accept") or "application/json",
                "user-agent": "xh-e2e-harness/1.0"}
        for h in ("x-payment", "payment-signature", "content-type"):
            if self.headers.get(h):
                hdrs[h] = self.headers.get(h)
        if self.headers.get("x-payment"):
            # keep the raw header so the exact browser payload can be re-examined offline
            try:
                with open("/tmp/e2e-x-payment.b64", "w", encoding="utf-8") as fh:
                    fh.write(self.headers["x-payment"])
            except OSError:
                pass
        req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                hd = {k.lower(): v for k, v in r.headers.items()}
                out = r.read()
                extra = {k: v for k, v in hd.items() if k in
                         ("payment-required", "payment-response", "x-payment-response", "x-price-usdc",
                          "x-pay-to", "x-network", "content-disposition", "x-no-charge", "x-cash-memo")}
                return self._send(r.status, out, hd.get("content-type", "application/json"), extra)
        except urllib.error.HTTPError as e:
            hd = {k.lower(): v for k, v in e.headers.items()}
            extra = {k: v for k, v in hd.items() if k in
                     ("payment-required", "payment-response", "x-payment-response", "x-price-usdc",
                      "x-pay-to", "x-network", "content-disposition", "x-no-charge", "x-cash-memo")}
            return self._send(e.code, e.read(), hd.get("content-type", "application/json"), extra)
        except Exception as e:  # noqa: BLE001
            return self._send(502, json.dumps({"error": f"proxy: {type(e).__name__}: {e}"}).encode(),
                              "application/json")

    def do_HEAD(self):
        self.do_GET()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=9055)
    ap.add_argument("--cap-usdc", type=float, default=CAP_USDC)
    a = ap.parse_args()
    Handler.cap_usdc = a.cap_usdc
    from eth_account import Account
    me = Account.from_key(open(KEY_FILE).read().strip()).address
    print(f"e2e harness on http://127.0.0.1:{a.port} — wallet={me} cap=${a.cap_usdc} live={LIVE}", flush=True)
    with socketserver.ThreadingTCPServer(("127.0.0.1", a.port), Handler) as srv:
        srv.allow_reuse_address = True
        srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
