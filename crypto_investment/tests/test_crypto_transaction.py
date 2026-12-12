from datetime import datetime

from psycopg2 import IntegrityError

from odoo.tests.common import TransactionCase
from odoo.tools import mute_logger


class TestCryptoTransaction(TransactionCase):
    def setUp(self):
        super().setUp()
        self.asset_model = self.env["crypto.investment.asset"]
        self.holding_model = self.env["crypto.investment.holding"]
        self.transaction_model = self.env["crypto.investment.transaction"]
        self.asset = self.asset_model.create(
            {
                "name": "Bitcoin",
                "symbol": "BTC",
                "asset_type": "crypto",
                "blockchain": "Bitcoin",
                "current_price": 50000.0,
            }
        )
        self.holding = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "manual",
                "quantity": 2.0,
                "location": "Hardware Wallet",
            }
        )

    def test_create_buy_transaction(self):
        """Test creating a buy transaction"""
        transaction = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": self.holding.id,
                "transaction_type": "buy",
                "quantity": 1.0,
                "price": 40000.0,
                "timestamp": datetime.now(),
                "tx_hash": "abc123def456",
            }
        )
        self.assertEqual(transaction.transaction_type, "buy")
        self.assertEqual(transaction.quantity, 1.0)
        self.assertEqual(transaction.price, 40000.0)

    def test_create_sell_transaction(self):
        """Test creating a sell transaction"""
        transaction = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": self.holding.id,
                "transaction_type": "sell",
                "quantity": 0.5,
                "price": 50000.0,
                "timestamp": datetime.now(),
                "tx_hash": "xyz789uvw012",
            }
        )
        self.assertEqual(transaction.transaction_type, "sell")
        self.assertEqual(transaction.quantity, 0.5)

    def test_transaction_total_computed(self):
        """Test that transaction total is computed"""
        transaction = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": self.holding.id,
                "transaction_type": "buy",
                "quantity": 1.0,
                "price": 40000.0,
                "timestamp": datetime.now(),
            }
        )
        transaction.flush_model()
        transaction.invalidate_model()
        self.assertEqual(transaction.total_value, 40000.0)

    def test_transaction_net_cost_sell(self):
        """Test net cost on a sell transaction (gross minus fee)"""
        transaction = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": self.holding.id,
                "transaction_type": "sell",
                "quantity": 1.0,
                "price": 55000.0,
                "fee": 100.0,
                "timestamp": datetime.now(),
            }
        )
        transaction.flush_model()
        transaction.invalidate_model()
        self.assertEqual(transaction.total_value, 55000.0)
        self.assertEqual(transaction.net_cost, 54900.0)

    def test_transaction_requires_asset(self):
        """Test that transaction requires an asset"""
        with (
            mute_logger("odoo.sql_db"),
            self.assertRaises(IntegrityError),
            self.env.cr.savepoint(),
        ):
            self.transaction_model.create(
                {
                    "holding_id": self.holding.id,
                    "transaction_type": "buy",
                    "quantity": 1.0,
                    "price": 40000.0,
                }
            )

    def test_transaction_requires_quantity(self):
        """Test that transaction requires a quantity"""
        with (
            mute_logger("odoo.sql_db"),
            self.assertRaises(IntegrityError),
            self.env.cr.savepoint(),
        ):
            self.transaction_model.create(
                {
                    "asset_id": self.asset.id,
                    "holding_id": self.holding.id,
                    "transaction_type": "buy",
                    "price": 40000.0,
                }
            )

    def test_transaction_listing_with_filter(self):
        """Test filtering transactions by type"""
        buy_tx = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": self.holding.id,
                "transaction_type": "buy",
                "quantity": 1.0,
                "price": 40000.0,
                "timestamp": datetime.now(),
            }
        )
        sell_tx = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": self.holding.id,
                "transaction_type": "sell",
                "quantity": 0.5,
                "price": 50000.0,
                "timestamp": datetime.now(),
            }
        )
        buy_transactions = self.transaction_model.search(
            [("transaction_type", "=", "buy")]
        )
        self.assertIn(buy_tx, buy_transactions)
        self.assertNotIn(sell_tx, buy_transactions)

    def test_transaction_blockchain_hash_unique(self):
        """Test that blockchain hash is handled correctly"""
        tx1 = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": self.holding.id,
                "transaction_type": "buy",
                "quantity": 1.0,
                "price": 40000.0,
                "tx_hash": "abc123",
                "timestamp": datetime.now(),
            }
        )
        tx2 = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": self.holding.id,
                "transaction_type": "buy",
                "quantity": 1.0,
                "price": 40000.0,
                "tx_hash": "abc123",
                "timestamp": datetime.now(),
            }
        )
        self.assertEqual(tx1.tx_hash, tx2.tx_hash)

    def test_create_bank_statement_line(self):
        """Crypto transaction can create a BTC bank statement line for reconciliation."""
        journal = self.env["account.journal"].search(
            [("type", "=", "bank"), ("company_id", "=", self.env.company.id)], limit=1
        )
        if not journal:
            suspense = self.env["account.account"].create(
                {
                    "code": "BTCSUSP",
                    "name": "BTC Suspense",
                    "account_type": "asset_current",
                    "company_id": self.env.company.id,
                }
            )
            journal = self.env["account.journal"].create(
                {
                    "name": "BTC Test",
                    "code": "BTCT",
                    "type": "bank",
                    "company_id": self.env.company.id,
                    "suspense_account_id": suspense.id,
                }
            )
        elif not journal.suspense_account_id:
            journal.suspense_account_id = self.env["account.account"].create(
                {
                    "code": "BTCSUSP2",
                    "name": "BTC Suspense",
                    "account_type": "asset_current",
                    "company_id": self.env.company.id,
                }
            )
        tx = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": self.holding.id,
                "transaction_type": "transfer_in",
                "quantity": 0.001,
                "price": 50000.0,
                "timestamp": datetime.now(),
                "tx_hash": "txhash-statement-line-1",
            }
        )
        line = tx.create_bank_statement_line(journal)
        self.assertTrue(line)
        self.assertEqual(tx.statement_line_id, line)
        self.assertEqual(line.amount, 0.001)
        self.assertIn("txhash-statement", line.payment_ref)

    def test_create_bank_statement_line_dedup_by_tx_hash(self):
        """Same tx_hash in same journal reuses existing statement line."""
        journal = self.env["account.journal"].search(
            [("type", "=", "bank"), ("company_id", "=", self.env.company.id)], limit=1
        )
        if not journal:
            suspense = self.env["account.account"].create(
                {
                    "code": "BTCSUSP",
                    "name": "BTC Suspense",
                    "account_type": "asset_current",
                    "company_id": self.env.company.id,
                }
            )
            journal = self.env["account.journal"].create(
                {
                    "name": "BTC Test",
                    "code": "BTCT",
                    "type": "bank",
                    "company_id": self.env.company.id,
                    "suspense_account_id": suspense.id,
                }
            )
        elif not journal.suspense_account_id:
            journal.suspense_account_id = self.env["account.account"].create(
                {
                    "code": "BTCSUSP2",
                    "name": "BTC Suspense",
                    "account_type": "asset_current",
                    "company_id": self.env.company.id,
                }
            )
        tx1 = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": self.holding.id,
                "transaction_type": "transfer_in",
                "quantity": 0.002,
                "price": 50000.0,
                "timestamp": datetime.now(),
                "tx_hash": "txhash-dedup-1",
            }
        )
        tx2 = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": self.holding.id,
                "transaction_type": "transfer_in",
                "quantity": 0.002,
                "price": 50000.0,
                "timestamp": datetime.now(),
                "tx_hash": "txhash-dedup-1",
            }
        )
        line1 = tx1.create_bank_statement_line(journal)
        line2 = tx2.create_bank_statement_line(journal)
        self.assertEqual(line1, line2)
        self.assertEqual(tx2.statement_line_id, line1)

    def test_draft_transaction_cannot_create_statement_line(self):
        journal = self.env["account.journal"].search(
            [("type", "=", "bank"), ("company_id", "=", self.env.company.id)], limit=1
        )
        if not journal:
            suspense = self.env["account.account"].create(
                {
                    "code": "BTCSUSP3",
                    "name": "BTC Suspense",
                    "account_type": "asset_current",
                    "company_id": self.env.company.id,
                }
            )
            journal = self.env["account.journal"].create(
                {
                    "name": "BTC Test",
                    "code": "BTCT3",
                    "type": "bank",
                    "company_id": self.env.company.id,
                    "suspense_account_id": suspense.id,
                }
            )
        tx = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": self.holding.id,
                "transaction_type": "transfer_in",
                "quantity": 0.001,
                "price": 50000.0,
                "timestamp": datetime.now(),
                "tx_hash": "txhash-draft-1",
                "source": "xpub_core",
                "source_ref": "txhash-draft-1:addr1",
                "sync_state": "draft",
            }
        )
        with self.assertRaises(Exception):
            tx.create_bank_statement_line(journal)

    def test_cross_source_onchain_dedup_statement_line(self):
        """WoS on-chain and XPUB Core same tx_hash reuse same statement line."""
        journal = self.env["account.journal"].search(
            [("type", "=", "bank"), ("company_id", "=", self.env.company.id)], limit=1
        )
        if not journal:
            suspense = self.env["account.account"].create(
                {
                    "code": "BTCSUSP4",
                    "name": "BTC Suspense",
                    "account_type": "asset_current",
                    "company_id": self.env.company.id,
                }
            )
            journal = self.env["account.journal"].create(
                {
                    "name": "BTC Test",
                    "code": "BTCT4",
                    "type": "bank",
                    "company_id": self.env.company.id,
                    "suspense_account_id": suspense.id,
                }
            )
        tx_wos = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": self.holding.id,
                "transaction_type": "transfer_in",
                "quantity": 0.01,
                "price": 50000.0,
                "timestamp": datetime.now(),
                "tx_hash": "txhash-cross-source-1",
                "source": "wos_onchain",
                "source_ref": "wos:txhash-cross-source-1",
                "sync_state": "confirmed",
            }
        )
        tx_core = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": self.holding.id,
                "transaction_type": "transfer_in",
                "quantity": 0.01,
                "price": 50000.0,
                "timestamp": datetime.now(),
                "tx_hash": "txhash-cross-source-1",
                "source": "xpub_core",
                "source_ref": "txhash-cross-source-1:addr1",
                "sync_state": "confirmed",
            }
        )
        line1 = tx_wos.create_bank_statement_line(journal)
        line2 = tx_core.create_bank_statement_line(journal)
        self.assertEqual(line1, line2)
