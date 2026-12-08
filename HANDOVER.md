# HANDOVER — XH Quantum-Safe Checker (untuk sesi lanjutan)

**Sesi Buku Sesi:** `xhquantum` · status `nunggu-boss` · tujuan: UI xhagents.xyz + layanan `quantum.xhagents.xyz`
(produk XH Quantum sudah lebih luas dari tujuan awal — baca bagian "Buka sesi lanjutan" di bawah).
**Catatan lengkap:** `/home/ubuntu/NOTE164.md` (peluncuran) + `/home/ubuntu/NOTE165.md` (UI + quote + buy-in-browser).
**Skill:** `web/quantum-safe-checker` (prosedur + jebakan terbukti).

## Keadaan hidup (semua tetap jalan walau sesi CLI ditutup)

| | |
|---|---|
| Layanan | `xh-quantum.service` (systemd, enabled) → uvicorn 127.0.0.1:8998, kode `/home/ubuntu/xh-quantum` |
| Situs | https://quantum.xhagents.xyz (docroot `/var/www/quantum.xhagents.xyz`, nginx `quantum.xhagents.xyz`) |
| Repo | https://github.com/33ai-wq/xh-quantum-safe-checker (commit produk terakhir `66e062e`; commit di atasnya hanya menyunting HANDOVER ini) |
| UI XH Agents | https://xhagents.xyz (docroot `/var/www/xhagents-www`, repo `xhagents-web` `266f6ad`) |
| Cron | `xh-quantum-quote-watch` (`a57ea9ed1d99`, */10, Telegram) · `xh-quantum-pricing-report` (`d861febdb823`, 08:05 harian) |
| Dompet uji | `0x99Cc2cA01841ca704C834415b5909bE591f36d27` · saldo USDC: **0,048286** (kunci di `/home/ubuntu/prpo_ai/keys/test_buyer.key`, mode 600) |

**8 Des 2026 — label status kini bahasa Inggris:** `SAFE` / `CAUTION` / `DANGER` / `NOT ASSESSABLE` (kunci `status`
`safe/caution/danger/not_assessable` dan ikon 🟢🟡🔴⚪ TIDAK berubah) di jawaban API, PDF, README; tombol dan kode
pembayaran tidak disentuh. Commit `66e062e`.

Harga publik (`pricing.json`): cek $0,05 · batch $0,05/alamat · rencana migrasi $0,10 · **PDF $3,99** (single, buy-in-browser LIVE) ·
PDF batch $14,99 (*coming soon* — belum dibangun/diuji) · audit Treasury/DAO mulai $49 (quote saja).

## Sisa pekerjaan (urut prioritas)

1. **Batch PDF "Buy in browser" ($14,99)** — belum ada UI multi-alamat, jadi tombolnya masih *coming soon*.
   Perlu: input daftar alamat (maks 50) + alur bayar yang sama tapi `POST /api/report/batch-pdf` + unduh,
   lalu **jendela uji** (harga uji lewat drop-in, lihat `DEPLOY.md` §7b) dan uji nyata sebelum dipasang.
2. **Klik-uji dengan wallet asli (opsional, verifikasi akhir Boss)** — top-up dompet uji dulu:
   $0,10 untuk uji $0,50, atau ≥$4 untuk uji harga asli $3,99. Rumus facilitator CDP: **saldo ≥ harga, tanpa margin**
   (`insufficient_funds` kalau kurang).
3. **Review Boss di browser** atas: tombol Buy PDF single-wallet (live), baris Harga gabungan (POST+GET = 1 baris),
   kartu quote (mailto + Copy email), dan kartu-kartu Exhibition Hall.

## Resep cepat (semua sudah terbukti)

```bash
# jendela harga uji (harga publik TIDAK disentuh) — lalu WAJIB dicabut sesudahnya
sudo tee /etc/systemd/system/xh-quantum.service.d/test-price.conf >/dev/null <<'EOF'
[Service]
Environment=XH_QUANTUM_PDF_TEST_PRICE=0.40
EOF
sudo systemctl daemon-reload && sudo systemctl restart xh-quantum.service
curl -s https://quantum.xhagents.xyz/health | grep -A4 test_price_override    # active:true
# ... uji ... lalu:
sudo rm -f /etc/systemd/system/xh-quantum.service.d/test-price.conf
sudo systemctl daemon-reload && sudo systemctl restart xh-quantum.service
curl -s https://quantum.xhagents.xyz/api/pricing | grep -m2 price_usdc          # kembali 3.99

# uji browser end-to-end (proxy + "wallet" uji; menandatangani typed data dari HALAMAN, dengan batas nominal)
/home/ubuntu/prpo_ai/venv/bin/python /home/ubuntu/xh-quantum/tests/e2e_browser_buy.py --port 9055
# lalu buka browser di http://127.0.0.1:9055/, suntik window.ethereum yang POST ke /sign, klik Buy

# uji bayar mesin (harness pembeli yang menolak sebelum menandatangani)
/home/ubuntu/prpo_ai/venv/bin/python /home/ubuntu/prpo_ai/pay_x402_sdk.py --wallet base_treasury \
  --url "https://quantum.xhagents.xyz/api/check?address=1BitcoinEaterAddressDontSendf59kuE" --max-usd 0.05

# uji offline + verifikasi live + audit armada
/home/ubuntu/prpo_ai/venv/bin/python -m unittest discover -s /home/ubuntu/xh-quantum/tests
/home/ubuntu/prpo_ai/venv/bin/python /home/ubuntu/xh-quantum/tests/verify_live.py
/usr/bin/python3 /home/ubuntu/xh-infra/audit.py          # 67 cek; unit/cron baru HARUS terdaftar di truth.json
```

## Jebakan yang sudah menelan waktu (jangan diulang)

- **Tanda tangan tanpa awalan `0x`** → facilitator CDP menjawab 400 dengan pesan menyesatkan
  `input does not contain the discriminator property "type"`. Halaman + harness sudah menormalkan/validasi.
- **`insufficient_funds`**: CDP menolak otorisasi di atas saldo pembeli. Uji batas: `ask_cdp_verify`-style probe
  (jumlah di bawah saldo → `isValid:true`; di atas → `insufficient_funds`).
- **Counter `served_without_payment`**: hanya verb berbayar yang dihitung; OPTIONS (preflight) & HEAD bukan bendera merah.
- **`certbot` sistem RUSAK** (`AttributeError: module 'lib' has no attribute 'GEN_EMAIL'`) → sertifikat baru lewat
  `/home/ubuntu/tools/certbot-venv`; perpanjangan otomatis semua sertifikat host ini terdampak (**keputusan Boss belum**).
- **Paginasi Bitcoin**: `/address/{addr}/txs/chain/{txid}`, bukan `/txs/chain/{txid}` (404).
- **bech32**: ekspansi HRP `[ord(x)>>5]+[0]+[ord(x)&31]`; panjang program `(len(prog)*5)//8`.
- **nginx**: `proxy_buffer_size 64k` wajib (blok 402 > 4 kB) dan `proxy_pass` tanpa URI.

## Buka sesi lanjutan (setelah Ctrl+C)

Sesi baru otomatis melihat baris `xhquantum` (hook Buku Sesi menyuntik daftar Sesi Terbuka). Langkah resmi
memindahkan baris itu ke sesi baru (agar `sesi lihat` menandainya sebagai sesi ini):

```bash
sesi siapa                                     # sid sesi baru
sesi batal belum-xxxxxxxx                      # HANYA jika muncul baris 'belum-…' untuk sesi ini
sesi buka xhquantum --session <sid-baru> --ganti \
  --tujuan "Lanjutan XH Quantum: batch PDF buy-in-browser + uji berdananya, lalu item lain di HANDOVER" \
  --bukti /home/ubuntu/NOTE164.md --bukti /home/ubuntu/NOTE165.md --bukti /home/ubuntu/xh-quantum/HANDOVER.md
sesi catat xhquantum --status nunggu-boss --pada boss \
  --bloker "batch PDF belum dibangun/diuji; butuh top-up dompet uji untuk klik-uji harga asli" \
  --langkah "1) batch PDF UI+uji, 2) top-up + klik-uji wallet asli, 3) review Boss"
```
