# DEPLOY — quantum.xhagents.xyz

Everything below is exactly what was run on the XH Agents VPS (6 Dec 2026). Subdomain DNS was created
by the owner in DNSPod; `quantum.xhagents.xyz` resolves to `43.128.111.166` (this host).

## 0. Prerequisites

* Python + FastAPI + x402 + eth-utils are already present in the shared XH Agents virtualenv
  `/home/ubuntu/prpo_ai/venv` (the service reuses it deliberately: the same x402 SDK build that the
  CDP facilitator already accepts, and no dependency drift).
* CDP credentials at `/home/ubuntu/prpo_ai/cdp/.env.cdp` (read at runtime, never copied into the repo).
* No paid data provider: Bitcoin reads go to `blockstream.info` with a `mempool.space` fallback; EVM
  reads go to six public JSON-RPC hosts with a fallback per chain.

## 1. Files

```bash
sudo mkdir -p /var/www/quantum.xhagents.xyz/.well-known
sudo cp /home/ubuntu/xh-quantum/static/index.html /var/www/quantum.xhagents.xyz/index.html
/usr/bin/python3 /home/ubuntu/xh-quantum/tools/build_discovery.py          # regenerate discovery from pricing.json
sudo cp /home/ubuntu/xh-quantum/deploy/well-known-x402.json /var/www/quantum.xhagents.xyz/.well-known/x402
sudo chown -R ubuntu:www-data /var/www/quantum.xhagents.xyz
```

## 2. systemd service

```bash
sudo cp /home/ubuntu/xh-quantum/xh-quantum.service /etc/systemd/system/xh-quantum.service
sudo systemctl daemon-reload
sudo systemctl enable --now xh-quantum.service
systemctl status xh-quantum.service --no-pager
curl -s http://127.0.0.1:8998/health
```

Environment (all optional, all with safe defaults):

| var | default | why |
|---|---|---|
| `XH_QUANTUM_PORT` | `8998` | loopback port |
| `XH_TREASURY_BASE` | `0x6cb53f00a586f7704e1f7121c2e397b579eb3ed0` | the fleet treasury — one source of truth |
| `XH_BUILDER_CODE` | `bc_51mt5z15` | Base Builder Code (ERC-8021) extension on the challenge |
| `XH_QUANTUM_FREE_PER_HOUR` | `10` | free UI checks per IP per hour |
| `XH_QUANTUM_MAX_BATCH` | `50` | hard cap on `POST /api/batch` |
| `XH_QUANTUM_CACHE_TTL` | `60` | seconds; a cached answer does **not** make a paid call free |
| `ETHERSCAN_API_KEY` | *(unset)* | optional; only used to add the EVM first-transaction date |

## 3. Rate-limit zone

```bash
sudo cp /home/ubuntu/xh-quantum/deploy/xh-quantum-limits.conf /etc/nginx/conf.d/xh-quantum-limits.conf
```

## 4. TLS

The system `certbot` is broken on this host (a `cryptography` upgrade left `pyOpenSSL` unable to import:
`AttributeError: module 'lib' has no attribute 'GEN_EMAIL'`). A clean virtualenv certbot was used instead:

```bash
sudo cp /home/ubuntu/xh-quantum/deploy/nginx-quantum-tmp.conf /etc/nginx/sites-available/quantum.xhagents.xyz
sudo ln -sf /etc/nginx/sites-available/quantum.xhagents.xyz /etc/nginx/sites-enabled/quantum.xhagents.xyz
sudo nginx -t && sudo systemctl reload nginx
sudo /home/ubuntu/tools/certbot-venv/bin/certbot certonly --webroot -w /var/www/html \
     -d quantum.xhagents.xyz --non-interactive --agree-tos --keep-until-expiring \
     --cert-name quantum.xhagents.xyz
# -> /etc/letsencrypt/live/quantum.xhagents.xyz/{fullchain,privkey}.pem  (expires 2027-03-05)
```

## 5. nginx site

```bash
sudo cp /home/ubuntu/xh-quantum/deploy/nginx-quantum.xhagents.xyz.conf /etc/nginx/sites-available/quantum.xhagents.xyz
sudo nginx -t && sudo systemctl reload nginx
```

Two details in that file matter:

* `proxy_buffer_size 64k` (+ buffers) — the 402 challenge carries the base64 payment terms **and** the
  Bazaar discovery metadata; nginx's default 4 kB header buffer turns a valid challenge into a 502.
* `proxy_pass http://127.0.0.1:8998;` with **no URI part**, so `/api/check` reaches the app unchanged
  (the x402 gate matches on the app path).

## 6. Verify

```bash
curl -s https://quantum.xhagents.xyz/health
curl -s https://quantum.xhagents.xyz/api/pricing | head -c 300
curl -s "https://quantum.xhagents.xyz/api/free-check?address=1BitcoinEaterAddressDontSendf59kuE"
curl -si "https://quantum.xhagents.xyz/api/check?address=34xp4vRoCGJym3xR7yCVPFHoCNxv4Twseo" | head -20   # -> 402
/home/ubuntu/prpo_ai/venv/bin/python /home/ubuntu/xh-quantum/tests/verify_live.py
```

## 7. Prove the paid path (needs one funded buyer wallet)

The buyer harness already exists and enforces a price ceiling, an asset allowlist and a balance check
**before** signing:

```bash
/home/ubuntu/prpo_ai/venv/bin/python /home/ubuntu/prpo_ai/pay_x402_sdk.py \
   --wallet base_treasury \
   --url "https://quantum.xhagents.xyz/api/check?address=1BitcoinEaterAddressDontSendf59kuE" \
   --max-usd 0.05 --dry                     # drop --dry to actually settle
```

It needs ≥ $0.05 USDC on Base in the payer wallet. At deploy time
`0x99Cc2cA01841ca704C834415b5909bE591f36d27` held `0.048286` USDC, so it refuses — correctly.

## 8. Price changes

Edit `pricing.json`, then restart: `sudo systemctl restart xh-quantum`. To keep the discovery
document in step, also re-run `tools/build_discovery.py` and copy it (step 1).
