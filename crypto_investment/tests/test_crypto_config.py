# -*- coding: utf-8 -*-
from odoo.addons.crypto_investment.models.crypto_config import (
    get_gap_limit,
    get_max_derivation_count,
)
from odoo.tests.common import TransactionCase


class TestCryptoConfig(TransactionCase):
    def setUp(self):
        super().setUp()
        self.ICP = self.env["ir.config_parameter"].sudo()
        self.ICP.set_param("crypto.investment.gap_limit", "20")
        self.ICP.set_param("crypto.investment.max_derivation_count", "50")

    def test_defaults(self):
        self.assertEqual(get_gap_limit(self.env), 20)
        self.assertEqual(get_max_derivation_count(self.env), 50)

    def test_gap_limit_is_configurable(self):
        self.ICP.set_param("crypto.investment.gap_limit", "200")
        xpub = self.env["crypto.investment.xpub"].create(
            {"name": "Config Test", "asset_type": "btc", "key_type": "master"}
        )
        self.assertEqual(xpub.gap_limit, 200)

    def test_invalid_values_fall_back_to_defaults(self):
        self.ICP.set_param("crypto.investment.gap_limit", "not-a-number")
        self.ICP.set_param("crypto.investment.max_derivation_count", "0")
        self.assertEqual(get_gap_limit(self.env), 20)
        self.assertEqual(get_max_derivation_count(self.env), 50)
