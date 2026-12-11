import os
import unittest

from odoo.tests.common import TransactionCase


@unittest.skipUnless(
    os.environ.get("BITCOIN_CORE_REGTEST_URL"), "BITCOIN_CORE_REGTEST_URL not set"
)
class TestCryptoCoreRegtestVectors(TransactionCase):
    """Validate XPUB descriptor derivation against a live Bitcoin Core regtest node.

    This test is intentionally skipped in normal CI. It provides a real
    Core-backed validation path for decision 6 when a regtest node is available.
    """

    XPUB_TV1 = "xpub661MyMwAqRbcFtXgS5sYJABqqG9YLmC4Q1Rdap9gSE8NqtwybGhePY2gZ29ESFjqJoCu1Rupje8YtGqsefD265TMg7usUDFdp6W1EGMcet8"

    def setUp(self):
        super().setUp()
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param("crypto.bitcoin_core.url", os.environ["BITCOIN_CORE_REGTEST_URL"])
        ICP.set_param(
            "crypto.bitcoin_core.rpc_user",
            os.environ.get("BITCOIN_CORE_REGTEST_USER", ""),
        )
        ICP.set_param(
            "crypto.bitcoin_core.rpc_password",
            os.environ.get("BITCOIN_CORE_REGTEST_PASSWORD", ""),
        )
        ICP.set_param(
            "crypto.bitcoin_core.network",
            os.environ.get("BITCOIN_CORE_REGTEST_NETWORK", "regtest"),
        )
        ICP.set_param(
            "crypto.bitcoin_core.wallet",
            os.environ.get("BITCOIN_CORE_REGTEST_WALLET", ""),
        )

    def test_tv1_p2pkh_deriveaddresses(self):
        core = self.env["crypto.bitcoin.core"]
        desc = f"pkh({self.XPUB_TV1}/0/*)"
        info = core.get_descriptor_info(desc)
        checksum = info["checksum"]
        derived = core.derive_addresses(f"{desc}#{checksum}", [0, 1])
        self.assertEqual(
            derived,
            [
                "12CL4K2eVqj7hQTix7dM7CVHCkpP17Pry3",
                "13Q3u97PKtyERBpXg31MLoJbQsECgJiMMw",
            ],
        )
