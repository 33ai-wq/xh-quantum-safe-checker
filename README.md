# XH Quantum-Safe Checker

Check one **public** Bitcoin or EVM address and answer three questions:

1. what script / account type is it,
2. is its public key **already exposed on-chain**,
3. what should the owner do about it.

Live: <https://quantum.xhagents.xyz> — free check in the browser, JSON + PDF over x402 (USDC on Base).

> **What this measures:** public-key exposure on-chain, **not** whether a wallet is currently being
> attacked, and **not** a guarantee that funds are safe from a future quantum attack. The status is a
> deterministic function of live chain data (no LLM anywhere). If a chain read fails the API answers
> **502 "could not fetch data, try again"** and nothing is charged — it never falls back to "safe".

## Dump

| | |
|---|---|
| Free UI check | `GET /api/free-check?address=…` · 10 checks/hour/IP |
| Single check (JSON) | `GET /api/check?address=…` · **$0.05** |
| Batch (≤50) | `POST /api/batch` `{"addresses":[…]}` · **$0.05 per address**, the 402 quotes the total |
| Migration plan | `GET /api/migration-plan?address=…` · **$0.10** |
| PDF report, one wallet | `GET`/`POST /api/report/pdf` · **$3.99** — **browser buy LIVE** (tested end-to-end, real settlement); agents pay the same route over x402 |
| PDF report, batch | `POST /api/report/batch-pdf` · **$14.99** (browser button still "coming soon": the batch UI is not built and untested checkout buttons are not shipped) |
| Treasury/DAO audit | >50 addresses or multisig · **from $49**, quote only, no automated checkout |
| Price list | `GET /api/pricing` (source of truth: `pricing.json`) |
| Discovery | `GET /.well-known/x402` · health: `GET /health` |

Prices are **minimums** and live in `pricing.json`, so they can be changed without touching the code.
Settlement: x402 `exact`, USDC on Base (`eip155:8453`), pay-to `0x6cb53f00a586f7704e1f7121c2e397b579eb3ed0`
(the existing XH Agents treasury), through the same CDP facilitator and Base Builder Code extension the
rest of the fleet uses. **No paid data provider** is used anywhere.

### Status values

| | meaning |
|---|---|
| 🟢 **AMAN** | non-Taproot address with no outgoing transaction yet (only the key *hash* is visible), or a never-used address |
| 🟡 **WASPADA** | key is already visible (a spend happened, or a Taproot output exists) but the balance is empty |
| 🔴 **BAHAYA** | key is visible **and** there is a balance — a reused address, or any funded Taproot address |
| ⚪ **TIDAK DAPAT DINILAI** | contract code is deployed at the address (smart wallet / contract): a public-key assessment does not apply |

EIP-7702 delegated EOAs (`0xef0100…`) are still assessed **as EOAs** — that delegation is not a contract
account. Taproot is treated conservatively: a script-path-only spend can be more private, but that cannot
be told from the address alone.

## Input validation (hard refusals)

* seed phrase (12/24 words), 64-hex private key, WIF (`5…`/`K…`/`L…`) or an `xpub` are **refused** with:
  *"Never paste a seed phrase or a private key anywhere. I only need a public address."*
* Bitcoin: base58check for `1…`/`3…`, **bech32/bech32m checksum** for `bc1q…`/`bc1p…` (mainnet only).
* EVM: `0x` + 40 hex, and an **EIP-55** checksum must verify when the address is mixed-case.
* A single-character typo in any of the above is refused (see `tests/test_checksums.py`).
* The address is never stored and never written to a log line; the usage table keeps anonymous counters
  only (day · route · outcome · count).

## Layout

```
app.py             FastAPI service: free + paid routes, x402 gate, counters, cache, rate limit
quantum_check.py   the deterministic rules (Bitcoin + six EVM chains), validation, exposure date
pdf_report.py      dependency-free PDF writer (valid PDF 1.4, xref, Helvetica AFM widths)
pricing.json       prices (edit here, restart the service)
static/index.html  the whole UI: one input, one button, result card, Pricing tab, Context tab
deploy/            nginx site, rate-limit zone, discovery document, systemd unit
tools/build_discovery.py   regenerate /.well-known/x402 from pricing.json
tests/             offline unit tests, live verification, evidence JSON
```

## Run and deploy

See **DEPLOY.md**. Short version:

```bash
cd /home/ubuntu/xh-quantum
XH_QUANTUM_PORT=8998 /home/ubuntu/prpo_ai/venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8998
```

## Tests

```bash
/home/ubuntu/prpo_ai/venv/bin/python -m unittest discover -s tests -p "test_*.py"   # 25 offline tests, no network
/home/ubuntu/prpo_ai/venv/bin/python tests/verify_live.py                            # real upstreams + public origin
```

## Verified test addresses (checked live, 6 Dec 2026)

| address | type | result | balance |
|---|---|---|---|
| `1BitcoinEaterAddressDontSendf59kuE` | P2PKH | 🟢 AMAN — 5,898 deposits, 0 spends | 13.41974675 BTC |
| `34xp4vRoCGJym3xR7yCVPFHoCNxv4Twseo` | P2SH | 🔴 BAHAYA — 451 spent txos (reused) | 248,597.59320425 BTC |
| `3GRrBhs8U2rf6G5cPHCuWQWhUQNC3cLi4J` | P2SH | 🟡 WASPADA — exposed 2026-11-27, emptied | 0 BTC |
| `bc1p0qgmkuz3uqhzkz9j3utm6n5dkrsg3vmq3pn33grknxhk8dyxnecsuu29an` | P2TR | 🔴 BAHAYA — Taproot, key visible from 2026-11-25 | 0.05113857 BTC |
| `0xD77E432009Df8817de3aD45e221Aed3B2A73172A` | contract (minimal proxy) | ⚪ TIDAK DAPAT DINILAI | 0.00000792 ETH on Base |
| `0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045` | EIP-7702 delegated EOA | 🔴 BAHAYA — nonce 70 on Base, 5,975 on Ethereum | 602.16 native across 6 chains |

Full machine-readable evidence: `tests/evidence/verified-20261206.json`.

## Paid-path proof — done (6 Dec 2026)

| route | price | result | settlement tx (Base) |
|---|---|---|---|
| `GET /api/check` | $0.05 | HTTP 200 + the result card | `0xacb27401d78a967c35194dd9ba12ca33e2a194bcde91cefb0a7d824e4bf669cb` |
| `POST /api/batch` (1 address) | $0.05 | HTTP 200 + the batch result | `0xe2cdb6fdb6dfb3d619b4ca0dcdf569fccd96c279b8c5ed25a349cdf849531b31` |

Re-checked independently from the receipts (read-only): both transactions are `status=1`, blocks 66507157
and 66507543, and each carries an ERC-20 `Transfer` of exactly **0.050000 USDC** from the payer
`0x99Cc2cA01841ca704C834415b5909bE591f36d27` to the treasury
`0x6cb53f00a586f7704e1f7121c2e397b579eb3ed0` — **0.100000 USDC settled** in total. Raw response bodies plus
the settlement receipts are in `tests/evidence/paid-call-*-20261206.json`. A 2-address batch challenge
(unpaid, therefore free) quoted **$0.10**, so the batch total really is computed from the body you post.

## Browser purchase — live and tested end-to-end (6 Dec 2026)

The Pricing tab's PDF row is a real checkout now: connect a wallet (injected EIP-1193 / EIP-6963 —
MetaMask, Coinbase Wallet, Rabby… — or WalletConnect for mobile, loaded from the fleet's existing
bundle), the page checks the network (Base, with a switch/add-chain offer), signs **one EIP-712
`TransferWithAuthorization`** (EIP-3009, so the buyer pays no gas — the CDP facilitator submits it),
then retries the *same* request with the `X-PAYMENT` envelope. The server verifies, builds the PDF
**first**, and only then settles: a failed chain read answers 502 with **no charge**.

Verified with real money: `GET /api/report/pdf` bought in a browser at a **test price of $0.40** —
HTTP 200 `application/pdf`, **4711 bytes written to disk by the download**, settlement
`0x7e3c509819e37c0ff89eb0d90f41f2fb892733b935b9552ed1fc3c1c149d835d` (block 66911505, 0.40 USDC
payer→treasury, re-checked from the receipt). Evidence: `tests/evidence/browser-buy-20261206.json`.
The same day, `GET /api/migration-plan` settled at its published $0.10
(`0xab5d1f5d…`). The published PDF price stayed **$3.99** throughout and is back in force.

One finding worth keeping: a signature sent **without a `0x` prefix** makes the CDP facilitator reject
the whole payload with a misleading `input does not contain the discriminator property "type"`. The
page now normalises and validates the signature (`0x` + 130 hex) before sending.

## Honest gaps

* The **batch PDF** ("Buy in browser", $14.99) is still **coming soon**: it needs a multi-address input
  and its own funded test window; an untested checkout button is never shipped.
* The browser test's **wallet** step is emulated by `tests/e2e_browser_buy.py` (it signs with the funded
  test key and refuses anything outside Base-USDC→our-treasury under a cap). A real wallet signs the
  identical payload — the click-through with a real hardware wallet is the owner's final check.
* `ETHERSCAN_API_KEY` is not configured, so no EVM first-transaction date is reported (the field is
  simply absent — it is never guessed).
* TLS renewal for `quantum.xhagents.xyz` was issued with a **virtualenv certbot**
  (`/home/ubuntu/tools/certbot-venv`) because the system `certbot` (2.9.0) is broken by a
  `cryptography` upgrade (`AttributeError: module 'lib' has no attribute 'GEN_EMAIL'`). The renewal
  config exists; the system renewal timer is the broken one — this affects every cert on the host and
  is reported to the owner rather than silently worked around.

## License

MIT — see `LICENSE`.
