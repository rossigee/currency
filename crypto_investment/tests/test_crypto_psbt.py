from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestCryptoPsbt(TransactionCase):
    def setUp(self):
        super().setUp()
        self.btc = self.env["res.currency"].search([("name", "=", "BTC")], limit=1)
        if not self.btc:
            self.btc = self.env["res.currency"].create(
                {"name": "BTC", "symbol": "₿", "rounding": 1e-06, "decimal_places": 8}
            )
        self.thb = self.env.ref("base.THB")
        self.env.company.currency_id = self.env.ref("base.USD")
        self.env["res.currency.rate"].search(
            [
                ("currency_id", "in", [self.btc.id, self.thb.id]),
                ("company_id", "=", self.env.company.id),
            ]
        ).unlink()
        self.env["res.currency.rate"].create(
            {
                "currency_id": self.thb.id,
                "rate": 40.0,
                "company_id": self.env.company.id,
            }
        )
        self.env["res.currency.rate"].create(
            {
                "currency_id": self.btc.id,
                "rate": 2e-05,
                "company_id": self.env.company.id,
            }
        )
        self.xpub = self.env["crypto.investment.xpub"].create(
            {
                "name": "Test Nunchuk",
                "asset_type": "btc",
                "key_type": "master",
                "xpub": "xpub6CRUapf2FjsDMUzvFVRLuu5CKHqYqxBX9rRKBrAmAnoVXDzvNJjdb4qghkDtDnYbmDjio9Zs7noQdT1ArVDYmohdcQgGoa1zV8ZbaVrNKNL",
            }
        )
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param("crypto.bitcoin_core.url", "http://bitcoin:8332")
        ICP.set_param("crypto.bitcoin_core.wallet", "odoo-watchonly")
        ICP.set_param("crypto.bitcoin_core.psbt_enabled", "1")

    def _make_psbt(self, **kw):
        vals = {
            "xpub_id": self.xpub.id,
            "destination_address": "bc1qexampleaddress0000000000000000000000",
            "amount": 12000,
            "currency_id": self.thb.id,
        }
        vals.update(kw)
        return self.env["crypto.investment.psbt"].create(vals)

    def test_select_utxos_and_fee(self):
        psbt = self._make_psbt(fee_rate_sat_vb=2.0)
        utxos = [
            {
                "txid": "a" * 64,
                "vout": 0,
                "address": "bc1qa",
                "amount_sat": 1000000,
                "scriptPubKey": "0014" + "00" * 20,
            }
        ]
        selected, fee_sat, change_sat = psbt._select_utxos(utxos, 600000, 2.0)
        self.assertEqual(len(selected), 1)
        self.assertGreater(fee_sat, 0)
        self.assertEqual(change_sat, 1000000 - 600000 - fee_sat)

    def test_select_utxos_insufficient(self):
        psbt = self._make_psbt(fee_rate_sat_vb=2.0)
        utxos = [
            {
                "txid": "a" * 64,
                "vout": 0,
                "address": "bc1qa",
                "amount_sat": 1000,
                "scriptPubKey": "0014" + "00" * 20,
            }
        ]
        with self.assertRaises(UserError):
            psbt._select_utxos(utxos, 600000, 2.0)

    def test_generate_psbt_uses_python_builder(self):
        psbt = self._make_psbt(fee_rate_sat_vb=1.0)
        fake_utxos = [
            {
                "txid": "b" * 64,
                "vout": 1,
                "address": "bc1qexampleaddress0000000000000000000000",
                "amount": 0.01,
                "scriptPubKey": "0014" + "11" * 20,
            }
        ]
        with (
            patch.object(
                type(self.env["crypto.bitcoin.core"]),
                "list_unspent",
                return_value=fake_utxos,
            ),
            patch.object(
                type(psbt),
                "_get_xpub_addresses",
                return_value=["bc1qexampleaddress0000000000000000000000"],
            ),
            patch.object(
                type(psbt),
                "_build_psbt",
                return_value=("cHNidP8BAHE=", {"inputs": 1, "outputs": 2}),
            ) as mock_build,
        ):
            psbt.action_generate_psbt()
        self.assertEqual(psbt.state, "generated")
        self.assertAlmostEqual(psbt.amount_btc, 0.006, places=8)
        self.assertEqual(psbt.psbt_base64, "cHNidP8BAHE=")
        self.assertTrue(psbt.psbt_file)
        mock_build.assert_called_once()

    def test_build_psbt_outpoint_matches_utxo_txid(self):
        """Regression: the unsigned tx must reference the real UTXO txid.

        Passing byte-reversed txid bytes to embit's ``TransactionInput``
        produced an outpoint hash that did not match the UTXO being spent, so
        signers (e.g. Nunchuk) silently discarded the PSBT.
        """
        from embit import psbt as embit_psbt

        psbt = self._make_psbt(fee_rate_sat_vb=1.0)
        txid = "9d345677077147af77469b3ebe728f213a15f07fe449665c68cd6c716a19f27a"
        destination = "bc1qnekwnmw9uxnqwn38q5pwr8ng446hraphldtfh8"
        selected = [
            {
                "txid": txid,
                "vout": 1,
                "address": destination,
                "amount_sat": 1000000,
                "scriptPubKey": "0014" + "11" * 20,
            }
        ]
        with (
            patch.object(
                type(psbt), "_get_change_address", return_value=(destination, 0)
            ),
            patch.object(type(psbt), "_add_bip32_derivation"),
            patch.object(type(psbt), "_add_output_bip32_derivation"),
        ):
            psbt_b64, _decoded = psbt._build_psbt(
                selected=selected,
                destination=destination,
                send_sat=600000,
                change_sat=399000,
                fee_sat=1000,
            )
        parsed = embit_psbt.PSBT.from_string(psbt_b64)
        self.assertEqual(bytes(parsed.tx.vin[0].txid).hex(), txid)
        self.assertEqual(parsed.tx.vin[0].vout, 1)

    def test_schedule_creates_psbt(self):
        schedule = self.env["crypto.investment.psbt.schedule"].create(
            {
                "name": "Monthly Nunchuk",
                "xpub_id": self.xpub.id,
                "destination_address": "bc1qexampleaddress0000000000000000000000",
                "amount": 12000,
                "currency_id": self.thb.id,
                "day_of_month": 1,
                "next_run": "2026-12-01",
                "fee_rate_sat_vb": 1.0,
            }
        )
        fake_utxos = [
            {
                "txid": "c" * 64,
                "vout": 0,
                "address": "bc1qexampleaddress0000000000000000000000",
                "amount": 0.01,
                "scriptPubKey": "0014" + "22" * 20,
            }
        ]
        with (
            patch.object(
                type(self.env["crypto.bitcoin.core"]),
                "list_unspent",
                return_value=fake_utxos,
            ),
            patch.object(
                type(self.env["crypto.investment.psbt"]),
                "_get_xpub_addresses",
                return_value=["bc1qexampleaddress0000000000000000000000"],
            ),
            patch.object(
                type(self.env["crypto.investment.psbt"]),
                "_build_psbt",
                return_value=("cHNidP8BAHE=", {"inputs": 1}),
            ),
        ):
            self.env["crypto.investment.psbt.schedule"].cron_generate_scheduled_psbts()
        today = fields.Date.context_today(self.env["crypto.investment.psbt.schedule"])
        self.assertEqual(schedule.last_run, today)
        self.assertEqual(schedule.next_run.isoformat(), "2027-01-01")
        self.assertTrue(schedule.last_psbt_id)
        self.assertEqual(schedule.last_psbt_id.state, "generated")
