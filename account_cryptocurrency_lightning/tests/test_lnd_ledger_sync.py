# Copyright 2025 Ross Golder
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

import base64
from unittest.mock import patch

from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase, tagged


class FakeLndClient:
    """Minimal LND client stub for ledger sync tests."""

    def __init__(self, invoice_pages=None, payment_pages=None):
        self.invoice_pages = invoice_pages or {}
        self.payment_pages = payment_pages or {}
        self.closed = False

    def list_invoices(self, num_max_invoices=100, index_offset=0, reversed=False):
        return self.invoice_pages.get(
            index_offset,
            {"invoices": [], "last_index_offset": index_offset},
        )

    def list_payments(
        self,
        max_payments=100,
        index_offset=0,
        reversed=False,
        include_incomplete=False,
    ):
        return self.payment_pages.get(
            index_offset,
            {"payments": [], "last_index_offset": index_offset},
        )

    def close(self):
        self.closed = True


@tagged("post_install", "-at_install")
class TestLndLedgerSync(TransactionCase):
    """Idempotent LND → crypto.investment.transaction sync."""

    def setUp(self):
        super().setUp()
        self.Provider = self.env["crypto.lightning.service.provider"]
        self.Tx = self.env["crypto.investment.transaction"]
        self.asset = self.env.ref("crypto_investment.crypto_asset_btc")
        self.provider = self.Provider.create(
            {
                "name": "Test LND",
                "rest_url": "https://lnd.example/v1",
            }
        )

    def test_normalize_lnd_id_hex_and_index(self):
        self.assertEqual(
            self.provider._normalize_lnd_id("ABCDEF"),
            "abcdef",
        )
        self.assertEqual(self.provider._normalize_lnd_id("42"), "42")

    def test_normalize_lnd_id_base64_hash(self):
        raw = bytes(range(32))
        b64 = base64.b64encode(raw).decode()
        self.assertEqual(self.provider._normalize_lnd_id(b64), raw.hex())

    def test_upsert_invoice_idempotent_and_empty_tx_hash(self):
        inv = {
            "settled": True,
            "r_hash": "aa" * 32,
            "amt_paid_sat": "1000",
            "settle_date": "1700000000",
        }
        first = self.provider._upsert_lnd_ledger_invoice(self.Tx, self.asset, inv)
        second = self.provider._upsert_lnd_ledger_invoice(self.Tx, self.asset, inv)
        self.assertEqual(first, "created")
        self.assertEqual(second, "updated")

        rows = self.Tx.search(
            [
                ("source", "=", "lnd_invoice"),
                ("source_ref", "=", f"lnd:invoice:{'aa' * 32}"),
            ]
        )
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows.tx_hash)
        self.assertEqual(rows.source, "lnd_invoice")
        self.assertFalse(rows.block_explorer_url)
        self.assertAlmostEqual(rows.quantity, 1000 / 100000000.0)

    def test_upsert_payment_and_skip_unsettled(self):
        pay = {
            "status": "SUCCEEDED",
            "payment_hash": "bb" * 32,
            "value_sat": "2500",
            "fee_sat": "5",
            "creation_date": "1700000100",
        }
        self.assertEqual(
            self.provider._upsert_lnd_ledger_payment(self.Tx, self.asset, pay),
            "created",
        )
        unsettled = {"settled": False, "r_hash": "cc" * 32, "value": "9"}
        # Direct upsert still writes; sync path skips unsettled. Assert skip filter
        # via action_sync_ledger below.
        client = FakeLndClient(
            invoice_pages={
                0: {
                    "invoices": [unsettled],
                    "last_index_offset": 1,
                }
            },
            payment_pages={
                0: {
                    "payments": [{"status": "FAILED", "payment_hash": "dd" * 32}],
                    "last_index_offset": 1,
                }
            },
        )
        with patch.object(type(self.provider), "_lnd_client", return_value=client):
            self.provider.action_sync_ledger()
        self.assertFalse(
            self.Tx.search(
                [
                    ("source_ref", "in", [f"lnd:invoice:{'cc' * 32}", f"lnd:payment:{'dd' * 32}"])
                ]
            )
        )
        self.assertTrue(client.closed)

    def test_pagination_iterators(self):
        client = FakeLndClient(
            invoice_pages={
                0: {
                    "invoices": [{"add_index": "1"}, {"add_index": "2"}],
                    "last_index_offset": 2,
                },
                2: {
                    "invoices": [{"add_index": "3"}],
                    "last_index_offset": 3,
                },
            },
            payment_pages={
                0: {
                    "payments": [{"payment_index": "10"}],
                    "last_index_offset": 10,
                },
                10: {
                    "payments": [{"payment_index": "11"}],
                    "last_index_offset": 11,
                },
            },
        )
        invoices = list(self.provider._iter_lnd_invoices(client, page_size=2))
        payments = list(self.provider._iter_lnd_payments(client, page_size=1))
        self.assertEqual([i["add_index"] for i in invoices], ["1", "2", "3"])
        self.assertEqual([p["payment_index"] for p in payments], ["10", "11"])

    def test_sync_creates_rows_from_pages(self):
        inv_hash = "ee" * 32
        pay_hash = "ff" * 32
        client = FakeLndClient(
            invoice_pages={
                0: {
                    "invoices": [
                        {
                            "settled": True,
                            "r_hash": inv_hash,
                            "amt_paid_sat": "500",
                            "settle_date": "1700000200",
                        }
                    ],
                    "last_index_offset": 1,
                }
            },
            payment_pages={
                0: {
                    "payments": [
                        {
                            "status": "SUCCEEDED",
                            "payment_hash": pay_hash,
                            "value_sat": "700",
                            "fee_sat": "1",
                            "creation_date": "1700000300",
                        }
                    ],
                    "last_index_offset": 1,
                }
            },
        )
        with patch.object(type(self.provider), "_lnd_client", return_value=client):
            result = self.provider.action_sync_ledger()
        self.assertEqual(result["tag"], "display_notification")
        inv = self.Tx.search(
            [("source", "=", "lnd_invoice"), ("source_ref", "=", f"lnd:invoice:{inv_hash}")]
        )
        pay = self.Tx.search(
            [("source", "=", "lnd_payment"), ("source_ref", "=", f"lnd:payment:{pay_hash}")]
        )
        self.assertEqual(len(inv), 1)
        self.assertEqual(len(pay), 1)
        self.assertFalse(inv.tx_hash)
        self.assertFalse(pay.tx_hash)
        self.assertFalse(inv.block_explorer_url)
        self.assertFalse(pay.block_explorer_url)

    def test_non_manager_denied(self):
        user = self.env["res.users"].create(
            {
                "name": "Lightning User",
                "login": "lightning_user_test",
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            self.env.ref("base.group_user").id,
                            self.env.ref(
                                "account_cryptocurrency_lightning.group_lightning_user"
                            ).id,
                        ],
                    )
                ],
            }
        )
        with self.assertRaises(ValidationError):
            self.provider.with_user(user).action_sync_ledger()
