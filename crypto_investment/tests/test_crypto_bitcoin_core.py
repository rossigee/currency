from unittest.mock import Mock, patch

from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import TransactionCase


class TestCryptoBitcoinCore(TransactionCase):
    def setUp(self):
        super().setUp()
        self.core = self.env["crypto.bitcoin.core"]
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param("crypto.bitcoin_core.url", "http://bitcoin:8332")
        ICP.set_param("crypto.bitcoin_core.rpc_user", "u")
        ICP.set_param("crypto.bitcoin_core.rpc_password", "p")
        ICP.set_param("crypto.bitcoin_core.network", "main")
        ICP.set_param("crypto.bitcoin_core.wallet", "")

    def test_mutating_rpc_denied(self):
        with self.assertRaises(ValidationError):
            self.core._rpc_call("sendtoaddress", ["bc1q...", 0.1])

    def test_unknown_rpc_denied(self):
        with self.assertRaises(ValidationError):
            self.core._rpc_call("stop")

    @patch("odoo.addons.crypto_investment.models.crypto_bitcoin_core.requests.post")
    def test_readiness_fails_when_ibd(self, mock_post):
        mock_post.return_value = Mock(
            status_code=200,
            json=lambda: {
                "result": {
                    "chain": "main",
                    "initialblockdownload": True,
                    "blocks": 100,
                    "headers": 200,
                    "verificationprogress": 0.5,
                },
                "error": None,
            },
        )
        with self.assertRaises(UserError):
            self.core.check_readiness()

    @patch("odoo.addons.crypto_investment.models.crypto_bitcoin_core.requests.post")
    def test_readiness_ok_when_synced(self, mock_post):
        def fake_post(url, json=None, auth=None, timeout=None):
            method = json["method"]
            if method == "getblockchaininfo":
                return Mock(
                    status_code=200,
                    json=lambda: {
                        "result": {
                            "chain": "main",
                            "initialblockdownload": False,
                            "blocks": 900000,
                            "headers": 900000,
                            "verificationprogress": 1.0,
                        },
                        "error": None,
                    },
                )
            if method == "getindexinfo":
                return Mock(
                    status_code=200,
                    json=lambda: {
                        "result": {"txindex": {"synced": True}},
                        "error": None,
                    },
                )
            raise AssertionError(method)

        mock_post.side_effect = fake_post
        res = self.core.check_readiness()
        self.assertEqual(res["chain"], "main")
        self.assertTrue(res["indexes"]["txindex"]["synced"])
