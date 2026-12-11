from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase


class TestCryptoBip32(TransactionCase):
    XPUB_TV1 = "xpub661MyMwAqRbcFtXgS5sYJABqqG9YLmC4Q1Rdap9gSE8NqtwybGhePY2gZ29ESFjqJoCu1Rupje8YtGqsefD265TMg7usUDFdp6W1EGMcet8"

    def setUp(self):
        super().setUp()
        self.bip32 = self.env["crypto.investment.bip32.utils"]

    def test_derive_different_indices_different_addresses(self):
        a0 = self.bip32.derive_address_from_xpub(
            self.XPUB_TV1, 0, 0, address_type="p2pkh"
        )["address"]
        a1 = self.bip32.derive_address_from_xpub(
            self.XPUB_TV1, 0, 1, address_type="p2pkh"
        )["address"]
        c0 = self.bip32.derive_address_from_xpub(
            self.XPUB_TV1, 1, 0, address_type="p2pkh"
        )["address"]
        self.assertNotEqual(a0, a1)
        self.assertNotEqual(a0, c0)
        self.assertTrue(a0.startswith("1"))

    def test_bip32_tv1_known_p2pkh_vectors(self):
        self.assertEqual(
            self.bip32.derive_address_from_xpub(
                self.XPUB_TV1, 0, 0, address_type="p2pkh"
            )["address"],
            "12CL4K2eVqj7hQTix7dM7CVHCkpP17Pry3",
        )
        self.assertEqual(
            self.bip32.derive_address_from_xpub(
                self.XPUB_TV1, 0, 1, address_type="p2pkh"
            )["address"],
            "13Q3u97PKtyERBpXg31MLoJbQsECgJiMMw",
        )
        self.assertEqual(
            self.bip32.derive_address_from_xpub(
                self.XPUB_TV1, 1, 0, address_type="p2pkh"
            )["address"],
            "1NwEtFZ6Td7cpKaJtYoeryS6avP2TUkSMh",
        )

    def test_hardened_derivation_rejected(self):
        with self.assertRaises(ValidationError):
            self.bip32._derive_pubkey(self.XPUB_TV1, [2147483648])

    def test_private_key_rejected(self):
        xprv = "xprv9s21ZrQH143K3QTDL4LXw2F7HEK3wJUD2nW2nRk4stbPy6cq3jPPqjiChkVvvNKmPGJxWUtg6LnF5kejMRNNU3TGtRBeJgk33yuGBxrMPHi"
        self.assertFalse(self.bip32.validate_xpub_format(xprv))

    def test_invalid_xpub_rejected(self):
        self.assertFalse(self.bip32.validate_xpub_format("not-an-xpub"))
        with self.assertRaises(Exception):
            self.bip32.derive_address_from_xpub("not-an-xpub", 0, 0)

    def test_multisig_p2wsh_sortedmulti(self):
        xpub2 = "xpub6ERApfZwUNrhLCkDtcHTcxd75RbzS1ed54G1LkBUHQVHQKqhMkhgbmJbZRkrgZw4koxb5JaHWkY4ALHY2grBGRjaDMzQLcgJvLJuZZvRcEL"
        res = self.bip32.generate_multisig_address(
            [self.XPUB_TV1, xpub2], 2, "p2wsh", change=0, index=0
        )
        self.assertTrue(res["derivation_success"])
        self.assertTrue(res["address"].startswith("bc1q"))
        self.assertEqual(res["threshold"], 2)

    def test_xpub_descriptor_builder(self):
        Xpub = self.env["crypto.investment.xpub"]
        xpub = Xpub.create(
            {
                "name": "Test",
                "asset_type": "btc",
                "key_type": "account",
                "xpub": self.XPUB_TV1,
                "derivation_path": "m/84'/0'/0'",
                "master_fingerprint": "abcd1234",
            }
        )
        desc = xpub.get_core_descriptors()
        self.assertIn("wpkh(", desc["descriptor"])
        self.assertIn("<0;1>/*", desc["descriptor"])
        self.assertIn("/0/*", desc["receive"])
        self.assertIn("/1/*", desc["change"])

    def test_taproot_derivation_fail_closed(self):
        with self.assertRaises(Exception):
            self.bip32.derive_address_from_xpub(
                self.XPUB_TV1, 0, 0, address_type="taproot"
            )

    def test_multisig_rejects_bad_threshold(self):
        with self.assertRaises(Exception):
            self.bip32.generate_multisig_address([self.XPUB_TV1], 2, "p2wsh")

    def test_tv1_script_type_vectors(self):
        self.assertEqual(
            self.bip32.derive_address_from_xpub(
                self.XPUB_TV1, 0, 0, address_type="p2sh-p2wpkh"
            )["address"],
            "3AfyxhpBVVLmBR4ZYX2onGzRqjv5QZ7FqD",
        )
        self.assertEqual(
            self.bip32.derive_address_from_xpub(
                self.XPUB_TV1, 0, 0, address_type="bech32"
            )["address"],
            "bc1qp5wfcq48h6d63wyy9qz0awtpfqwwv4sma86mhz",
        )

    def test_tv1_change_vectors(self):
        self.assertEqual(
            self.bip32.derive_address_from_xpub(
                self.XPUB_TV1, 1, 0, address_type="p2pkh"
            )["address"],
            "1NwEtFZ6Td7cpKaJtYoeryS6avP2TUkSMh",
        )
        self.assertEqual(
            self.bip32.derive_address_from_xpub(
                self.XPUB_TV1, 1, 0, address_type="bech32"
            )["address"],
            "bc1q7zwtzcqsm3k43ha0ac7nl8cz0hqrhckywf6sew",
        )

    def test_descriptor_builder_bip44_bip49(self):
        Xpub = self.env["crypto.investment.xpub"]
        for path, expected in [("m/44'/0'/0'", "pkh("), ("m/49'/0'/0'", "sh(wpkh(")]:
            rec = Xpub.create(
                {
                    "name": f"Test {path}",
                    "asset_type": "btc",
                    "key_type": "account",
                    "xpub": self.XPUB_TV1,
                    "derivation_path": path,
                    "master_fingerprint": "abcd1234",
                }
            )
            desc = rec.get_core_descriptors()
            self.assertTrue(desc["descriptor"].startswith(expected))

    def test_descriptor_builder_taproot_fail_closed(self):
        Xpub = self.env["crypto.investment.xpub"]
        rec = Xpub.create(
            {
                "name": "Taproot",
                "asset_type": "btc",
                "key_type": "account",
                "xpub": self.XPUB_TV1,
                "derivation_path": "m/86'/0'/0'",
                "master_fingerprint": "abcd1234",
            }
        )
        with self.assertRaises(Exception):
            rec.get_core_descriptors()
