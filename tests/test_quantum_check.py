#!/usr/bin/env python3
"""Offline, deterministic tests for the check rules — no network, no LLM.

Run: /home/ubuntu/prpo_ai/venv/bin/python -m unittest discover -s tests
"""
from __future__ import annotations

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import quantum_check as qc          # noqa: E402
import pdf_report                   # noqa: E402

SEED12 = ("abandon ability able about above absent absorb abstract absurd abuse access accident")
SEED24 = SEED12 + " achieve acid acoustic acquire across act action actor actress actual adapt"


def btc_stats(balance_sat, outgoing, received, tx_count=10):
    return lambda addr: {"balance_sat": balance_sat, "outgoing_txo": outgoing,
                         "received_txo": received, "tx_count": tx_count}


class TestInputRefusals(unittest.TestCase):
    def test_seed_phrase_12_and_24_words(self):
        for s in (SEED12, SEED24):
            with self.assertRaises(qc.InputError) as cm:
                qc.classify_input(s)
            self.assertTrue(cm.exception.hard_warning)
            self.assertIn("seed phrase", str(cm.exception).lower())

    def test_private_key_hex_and_wif(self):
        for bad in ("0x" + "a" * 64, "a" * 64, "5Kd3NBUAdUnhyzenEwVLy9pBKxSwXvE9FMPyR4UKZvpe6E3AgLr"):
            with self.assertRaises(qc.InputError) as cm:
                qc.classify_input(bad)
            self.assertTrue(cm.exception.hard_warning)

    def test_xpub_refused(self):
        with self.assertRaises(qc.InputError) as cm:
            qc.classify_input("xpub6CUGRUonZSQ4TWtTMmzXdrXDtypWKiKrhko4egpiMZbpiaQL2jkwSB1icqYh2cfDfVxdx4df189oLKnC5fSwqPfgyP3hooxujYzAu3fDVmz")
        self.assertTrue(cm.exception.hard_warning)

    def test_valid_addresses_accepted(self):
        cases = {
            "1BitcoinEaterAddressDontSendf59kuE": ("bitcoin", "P2PKH"),
            "3GRrBhs8U2rf6G5cPHCuWQWhUQNC3cLi4J": ("bitcoin", "P2SH"),
            "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4": ("bitcoin", "P2WPKH"),
            "bc1qrp33g0q5c5txsp9arysrx4k6zdkfs4nce4xj0gdcccefvpysxf3qccfmv3": ("bitcoin", "P2WSH"),
            "bc1p0qgmkuz3uqhzkz9j3utm6n5dkrsg3vmq3pn33grknxhk8dyxnecsuu29an": ("bitcoin", "P2TR"),
            "0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045": ("evm", "EOA (0x…)"),
            "0xd8da6bf26964af9d7eed9e03e53415d37aa96045": ("evm", "EOA (0x…)"),
        }
        for addr, want in cases.items():
            t = qc.classify_input(addr)
            self.assertEqual((t.network, t.kind), want, addr)

    def test_one_character_typo_is_refused(self):
        for bad in ("1BitcoinEaterAddressDontSendf59kuF",
                    "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t5",
                    "bc1p0qgmkuz3uqhzkz9j3utm6n5dkrsg3vmq3pn33grknxhk8dyxnecsuu29am",
                    "0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96046"):     # broken EIP-55 capitalisation
            with self.assertRaises(qc.InputError):
                qc.classify_input(bad)


class TestBitcoinRules(unittest.TestCase):
    """The six documented branches (a–f) of the Bitcoin rule set."""

    def card(self, kind, balance_sat, outgoing, received):
        t = qc.Target("x", "bitcoin", kind)
        self._orig_c = qc._btc_stats
        self._orig_d = qc._btc_exposure_date
        qc._btc_stats = btc_stats(balance_sat, outgoing, received)
        qc._btc_exposure_date = lambda addr, kind, max_pages=10: ("2021-05-01", True)
        try:
            return qc.check_bitcoin(t)
        finally:
            qc._btc_stats = self._orig_c
            qc._btc_exposure_date = self._orig_d

    def test_a_p2pkh_never_spent_is_safe(self):
        c = self.card("P2PKH", 150_000_000, 0, 1)
        self.assertEqual(c["status"], "safe")
        self.assertIn("only the hash", c["reason"])

    def test_b_p2sh_spent_with_balance_is_danger(self):
        self.assertEqual(self.card("P2SH", 100_000_000, 3, 5)["status"], "danger")

    def test_c_spent_and_empty_is_caution_with_zero_note(self):
        c = self.card("P2WPKH", 0, 3, 5)
        self.assertEqual(c["status"], "caution")
        self.assertIn(qc.ZERO_NOTE, c["notes"])

    def test_d_funded_taproot_is_danger(self):
        c = self.card("P2TR", 5_000_000, 0, 2)
        self.assertEqual(c["status"], "danger")
        self.assertIn("by design", c["reason"])

    def test_e_empty_taproot_is_caution(self):
        self.assertEqual(self.card("P2TR", 0, 2, 2)["status"], "caution")

    def test_f_never_used_is_safe(self):
        c = self.card("P2PKH", 0, 0, 0)
        self.assertEqual(c["status"], "safe")
        self.assertIn("never been used", c["reason"])

    def test_upstream_failure_is_never_safe(self):
        orig = qc._btc_stats

        def boom(addr):
            raise qc.UpstreamError("both explorers refused")

        qc._btc_stats = boom
        try:
            with self.assertRaises(qc.UpstreamError):
                qc.check_bitcoin(qc.Target("x", "bitcoin", "P2PKH"))
        finally:
            qc._btc_stats = orig


class TestEvmRules(unittest.TestCase):
    CHAINS = [(n, c, u, s) for (n, c, u, s) in qc.EVM_CHAINS]

    def run_with(self, code, nonce, balance="0x0", dead=()):
        calls = {}

        def fake_rpc(urls, method, params, timeout=8.0):
            if urls[0].startswith("http") and urls[0] in dead:
                raise qc.UpstreamError("down")
            name = [n for n, _c, u, _s in self.CHAINS if u[0] == urls[0]][0]
            if name in dead:
                raise qc.UpstreamError("down")
            calls.setdefault(name, {})
            if method == "eth_getCode":
                calls[name]["code"] = code
                return code
            if method == "eth_getTransactionCount":
                calls[name]["nonce"] = nonce
                return nonce
            calls[name]["balance"] = balance
            return balance

        orig = qc._rpc
        qc._rpc = fake_rpc
        try:
            return qc.check_evm(qc.Target("0xAbC", "evm", "EOA (0x…)"), with_exposure_date=False)
        finally:
            qc._rpc = orig

    def test_contract_is_not_assessable(self):
        c = self.run_with("0x60806040", "0x1")
        self.assertEqual(c["status"], "not_assessable")
        self.assertIn("smart-contract account", c["type"])

    def test_eip7702_delegation_is_still_an_eoa(self):
        c = self.run_with("0xef01001234", "0x1")
        self.assertEqual(c["status"], "danger")            # nonce > 0
        self.assertIn("EIP-7702", c["type"])

    def test_nonce_zero_is_safe_and_names_the_chains(self):
        c = self.run_with("0x", "0x0")
        self.assertEqual(c["status"], "safe")
        for n, _c, _u, _s in self.CHAINS:
            self.assertIn(n, c["reason"])

    def test_any_nonce_above_zero_is_danger(self):
        c = self.run_with("0x", "0x1")
        self.assertEqual(c["status"], "danger")

    def test_zero_balance_uses_the_evm_wording(self):
        c = self.run_with("0x", "0x0", balance="0x0")
        self.assertIn(qc.EVM_ZERO_NOTE, c["notes"])

    def test_dead_chain_is_reported_not_hidden(self):
        c = self.run_with("0x", "0x0", dead=("Polygon",))
        self.assertTrue(any("Polygon" in n for n in c["notes"]))

    def test_every_chain_dead_is_an_upstream_error(self):
        with self.assertRaises(qc.UpstreamError):
            self.run_with("0x", "0x0", dead=tuple(n for n, _c, _u, _s in self.CHAINS))


class TestReportDocument(unittest.TestCase):
    def test_pdf_is_a_valid_document_with_the_address(self):
        orig = qc._btc_stats
        qc._btc_stats = btc_stats(1_341_974_675, 0, 5898)
        try:
            card = qc.build_card("1BitcoinEaterAddressDontSendf59kuE", with_exposure_date=False)
        finally:
            qc._btc_stats = orig
        pdf = pdf_report.build_wallet_report(card)
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
        self.assertIn(b"1BitcoinEaterAddressDontSendf59kuE", pdf)
        self.assertIn(b"xref", pdf)
        self.assertGreater(len(pdf), 3000)

    def test_batch_report_lists_every_card(self):
        t = qc.Target("x", "bitcoin", "P2PKH")
        orig = qc._btc_stats
        qc._btc_stats = btc_stats(0, 3, 5)
        try:
            cards = [qc.build_card("1BitcoinEaterAddressDontSendf59kuE", with_exposure_date=False),
                     qc.build_card("3GRrBhs8U2rf6G5cPHCuWQWhUQNC3cLi4J", with_exposure_date=False)]
        finally:
            qc._btc_stats = orig
        pdf = pdf_report.build_batch_report(cards, "xhqb-test", "2026-12-06T00:00:00Z")
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        self.assertIn(b"xhqb-test", pdf)


class TestPricingShape(unittest.TestCase):
    def test_pricing_matches_the_hard_rules(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        p = json.load(open(os.path.join(root, "pricing.json")))
        self.assertEqual(p["currency"], "USDC")
        self.assertGreaterEqual(p["rules"]["minimum_per_check_usdc"], 0.05)
        self.assertEqual(p["free"]["ui_check"]["price_usdc"], 0)
        self.assertEqual(p["free"]["ui_check"]["rate_limit_per_hour_ip"], 10)
        by_id = {r["id"]: r for r in p["paid"] if r["method"] == "POST"}
        self.assertEqual(by_id["api-batch"]["price_usdc"], 0.05)
        self.assertEqual(by_id["api-batch"]["max_addresses"], 50)
        self.assertEqual(by_id["report-pdf"]["price_usdc"], 3.99)
        self.assertEqual(by_id["report-batch-pdf"]["price_usdc"], 14.99)
        self.assertEqual(by_id["report-pdf"]["human_checkout"], "live")  # single-wallet PDF: browser checkout live (tested 6 Dec 2026)
        self.assertEqual(by_id["report-batch-pdf"]["human_checkout"], "coming_soon")  # batch PDF: not built/tested yet, so no button
        self.assertEqual(p["quote_only"][0]["checkout"], "manual")
        self.assertEqual(p["rules"]["pay_to"], "0x6cb53f00a586f7704e1f7121c2e397b579eb3ed0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
