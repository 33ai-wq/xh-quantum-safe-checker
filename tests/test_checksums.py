#!/usr/bin/env python3
"""Checksum regression as a unittest module: real vectors must pass, single-character typos must fail."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import quantum_check as qc    # noqa: E402

VALID = {
    "P2PKH": "1BitcoinEaterAddressDontSendf59kuE",
    "P2SH": "3GRrBhs8U2rf6G5cPHCuWQWhUQNC3cLi4J",
    "P2WPKH": "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4",
    "P2WSH": "bc1qrp33g0q5c5txsp9arysrx4k6zdkfs4nce4xj0gdcccefvpysxf3qccfmv3",
    "P2TR": "bc1p0qgmkuz3uqhzkz9j3utm6n5dkrsg3vmq3pn33grknxhk8dyxnecsuu29an",
}
TYPO = [
    "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t5",   # bech32 checksum
    "bc1qrp33g0q5c5txsp9arysrx4k6zdkfs4nce4xj0gdcccefvpysxf3qccfmv4",
    "bc1p0qgmkuz3uqhzkz9j3utm6n5dkrsg3vmq3pn33grknxhk8dyxnecsuu29am",   # bech32m checksum
    "1BitcoinEaterAddressDontSendf59kuF",            # base58check
    "3GRrBhs8U2rf6G5cPHCuWQWhUQNC3cLi4K",
    "bc1p0xLxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqzk5jj0",  # mixed case is invalid
]


class TestChecksums(unittest.TestCase):
    def test_valid_vectors_classify_correctly(self):
        for want, addr in VALID.items():
            self.assertEqual(qc._bitcoin_address_kind(addr), want, addr)

    def test_single_character_typos_are_refused(self):
        for addr in TYPO:
            with self.assertRaises(ValueError):
                qc._bitcoin_address_kind(addr)

    def test_base58_vectors_fail_with_a_broken_checksum(self):
        # one flipped character in the payload must break the double-SHA256 checksum
        for addr in ("1BitcoinEaterAddressDontSendf59kuE", "3GRrBhs8U2rf6G5cPHCuWQWhUQNC3cLi4J"):
            broken = addr[:-1] + ("F" if addr[-1] != "F" else "G")
            with self.assertRaises(ValueError):
                qc._bitcoin_address_kind(broken)


if __name__ == "__main__":
    unittest.main(verbosity=2)
