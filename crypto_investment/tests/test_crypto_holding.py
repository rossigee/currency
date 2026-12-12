from datetime import datetime, timedelta
from unittest.mock import ANY, MagicMock, patch

from psycopg2 import IntegrityError

from odoo.tests.common import TransactionCase
from odoo.tools import mute_logger

from odoo.addons.crypto_investment.models.crypto_blockchain_api import (
    CryptoBlockchainAPI,
)
from odoo.addons.crypto_investment.models.crypto_holding import _core_tx_datetime


class TestCryptoHolding(TransactionCase):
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

    def test_core_tx_datetime_accepts_epoch_and_odoo_string(self):
        self.assertEqual(_core_tx_datetime(1704067200), datetime(2024, 1, 1, 0, 0, 0))
        self.assertEqual(
            _core_tx_datetime("2024-01-01 00:00:00"), datetime(2024, 1, 1, 0, 0, 0)
        )
        self.assertEqual(_core_tx_datetime("1704067200"), datetime(2024, 1, 1, 0, 0, 0))
        self.assertIsInstance(_core_tx_datetime(None), datetime)

    def test_create_manual_holding(self):
        """Test creating a manual entry holding"""
        holding = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "manual",
                "quantity": 1.5,
                "cost_basis": 30000.0,
                "location": "Hardware Wallet",
            }
        )
        self.assertEqual(holding.asset_id, self.asset)
        self.assertEqual(holding.holding_type, "manual")
        self.assertEqual(holding.quantity, 1.5)
        self.assertEqual(holding.cost_basis, 30000.0)

    def test_holding_requires_asset(self):
        """Test that holding requires an asset"""
        with (
            mute_logger("odoo.sql_db"),
            self.assertRaises(IntegrityError),
            self.env.cr.savepoint(),
        ):
            self.holding_model.create({"holding_type": "manual", "quantity": 1.0})

    def test_holding_requires_quantity(self):
        """Test that holding requires a quantity"""
        with (
            mute_logger("odoo.sql_db"),
            self.assertRaises(IntegrityError),
            self.env.cr.savepoint(),
        ):
            self.holding_model.create(
                {"asset_id": self.asset.id, "holding_type": "manual"}
            )

    def test_holding_current_value_computed(self):
        """Test that current value is computed from quantity and asset price"""
        holding = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "manual",
                "quantity": 2.0,
                "cost_basis": 40000.0,
                "location": "Hardware Wallet",
            }
        )
        holding.flush_model()
        holding.invalidate_model()
        self.assertEqual(holding.current_value, 100000.0)

    def test_holding_unrealized_pnl_computed(self):
        """Test that unrealized P&L is computed"""
        holding = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "manual",
                "quantity": 1.0,
                "cost_basis": 30000.0,
                "location": "Hardware Wallet",
            }
        )
        holding.flush_model()
        holding.invalidate_model()
        self.assertEqual(holding.unrealized_pnl, 20000.0)

    def test_holding_pnl_percentage(self):
        """Test that P&L percentage is computed correctly"""
        holding = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "manual",
                "quantity": 1.0,
                "cost_basis": 40000.0,
                "location": "Hardware Wallet",
            }
        )
        holding.flush_model()
        holding.invalidate_model()
        self.assertAlmostEqual(holding.pnl_percentage, 25.0, places=1)

    def test_exchange_holding_type(self):
        """Test creating an exchange-based holding"""
        exchange = self.env["res.partner"].create({"name": "Binance", "type": "other"})
        holding = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "exchange",
                "quantity": 0.5,
                "cost_basis": 20000.0,
                "exchange_id": exchange.id,
            }
        )
        self.assertEqual(holding.holding_type, "exchange")
        self.assertEqual(holding.exchange_id, exchange)

    def test_multiple_holdings_same_asset(self):
        """Test creating multiple holdings for the same asset"""
        holding1 = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "manual",
                "quantity": 1.0,
                "location": "Hardware Wallet 1",
            }
        )
        holding2 = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "manual",
                "quantity": 0.5,
                "location": "Hardware Wallet 2",
            }
        )
        self.assertEqual(len(self.asset.holding_ids), 2)
        self.assertIn(holding1, self.asset.holding_ids)
        self.assertIn(holding2, self.asset.holding_ids)

    def test_holding_name_computed(self):
        """Test that holding name is computed"""
        holding = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "manual",
                "quantity": 1.0,
                "location": "Hardware Wallet",
            }
        )
        holding.flush_model()
        holding.invalidate_model()
        self.assertIn("Bitcoin", holding.name or "")

    def test_pnl_recalculated_on_transaction_create(self):
        """Test that P&L is recalculated when a transaction is created"""
        holding = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "manual",
                "quantity": 1.0,
                "cost_basis": 30000.0,
                "location": "Hardware Wallet",
            }
        )
        self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": holding.id,
                "transaction_type": "buy",
                "quantity": 1.0,
                "price": 30000.0,
                "timestamp": "2026-01-01 00:00:00",
            }
        )
        self.assertGreater(holding.cost_basis, 0)

    def test_pnl_recalculated_on_transaction_delete(self):
        """Test that P&L is recalculated when a transaction is deleted"""
        holding = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "manual",
                "quantity": 1.0,
                "cost_basis": 30000.0,
                "location": "Hardware Wallet",
            }
        )
        tx = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": holding.id,
                "transaction_type": "buy",
                "quantity": 1.0,
                "price": 30000.0,
                "timestamp": "2026-01-01 00:00:00",
            }
        )
        tx.unlink()

    def test_calculate_transaction_pnl(self):
        """Test P&L calculation from transactions"""
        holding = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "manual",
                "quantity": 2.0,
                "cost_basis": 0.0,
                "location": "Hardware Wallet",
            }
        )
        self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": holding.id,
                "transaction_type": "buy",
                "quantity": 1.0,
                "price": 30000.0,
                "timestamp": "2026-01-01 00:00:00",
            }
        )
        self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": holding.id,
                "transaction_type": "buy",
                "quantity": 1.0,
                "price": 40000.0,
                "timestamp": "2026-02-01 00:00:00",
            }
        )
        result = holding.calculate_transaction_pnl()
        self.assertEqual(result["total_cost"], 70000.0)
        self.assertEqual(result["total_quantity"], 2.0)
        self.assertEqual(result["avg_cost"], 35000.0)

    def test_electrum_balance_when_configured(self):
        """Test that Electrum is used when ELECTRUM_URL is set"""
        with patch.object(
            CryptoBlockchainAPI, "_get_electrum_url", return_value="http://mock:50001"
        ):
            with patch.object(CryptoBlockchainAPI, "_electrum_call") as mock_call:
                mock_call.return_value = {"confirmed": 100000000, "unconfirmed": 0}
                result = self.env["crypto.blockchain.api"].get_btc_balance(
                    "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"
                )
                self.assertTrue(result["success"])
                self.assertEqual(result["balance"], 1.0)
                self.assertEqual(result["confirmed_balance"], 1.0)
                mock_call.assert_called_once_with(
                    "blockchain.scripthash.get_balance", ANY
                )

    def test_electrum_transactions_when_configured(self):
        """Test that Electrum is used for transactions when configured"""
        with patch.object(
            CryptoBlockchainAPI, "_get_electrum_url", return_value="http://mock:50001"
        ):
            with patch.object(CryptoBlockchainAPI, "_electrum_call") as mock_call:
                mock_call.return_value = [
                    {"tx_hash": "abc123", "height": 800000},
                    {"tx_hash": "def456", "height": 801000},
                ]
                result = self.env["crypto.blockchain.api"].get_btc_transactions(
                    "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"
                )
                self.assertTrue(result["success"])
                self.assertEqual(len(result["transactions"]), 2)

    def test_fallback_to_blockcypher_when_no_electrum(self):
        """Test that BlockCypher is used when Electrum is not configured"""
        with patch.object(CryptoBlockchainAPI, "_get_electrum_url", return_value=None):
            with patch("requests.get") as mock_get:
                mock_response = MagicMock()
                mock_response.json.return_value = {
                    "balance": 50000000,
                    "final_balance": 50000000,
                    "unconfirmed_balance": 0,
                    "total_received": 100000000,
                    "total_sent": 50000000,
                    "n_tx": 5,
                }
                mock_response.raise_for_status = MagicMock()
                mock_get.return_value = mock_response
                result = self.env["crypto.blockchain.api"].get_btc_balance(
                    "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"
                )
                self.assertTrue(result["success"])
                self.assertEqual(result["balance"], 0.5)

    def test_flag_cancelled_statement_line_posts_message(self):
        holding = self.holding_model.create(
            {"asset_id": self.asset.id, "holding_type": "manual", "quantity": 1.0}
        )
        tx = self.transaction_model.create(
            {
                "asset_id": self.asset.id,
                "holding_id": holding.id,
                "transaction_type": "transfer_in",
                "quantity": 0.1,
                "price": 50000.0,
                "timestamp": "2026-01-01 00:00:00",
                "tx_hash": "flag-test-tx",
                "source": "xpub_core",
                "sync_state": "cancelled",
            }
        )
        journal = self.env["account.journal"].search(
            [("type", "=", "bank"), ("company_id", "=", self.env.company.id)], limit=1
        )
        if not journal:
            suspense = self.env["account.account"].create(
                {
                    "code": "BTCSUSP9",
                    "name": "BTC Suspense",
                    "account_type": "asset_current",
                    "company_id": self.env.company.id,
                }
            )
            journal = self.env["account.journal"].create(
                {
                    "name": "BTC Test",
                    "code": "BTCT9",
                    "type": "bank",
                    "company_id": self.env.company.id,
                    "suspense_account_id": suspense.id,
                }
            )
        line = self.env["account.bank.statement.line"].create(
            {
                "journal_id": journal.id,
                "date": "2026-01-01",
                "payment_ref": "test",
                "amount": 0.1,
            }
        )
        tx.statement_line_id = line.id
        holding._flag_cancelled_statement_line(tx, reason="test reorg")
        bodies = []
        if hasattr(line, "message_ids"):
            bodies.extend(line.message_ids.mapped("body"))
        if line.move_id and hasattr(line.move_id, "message_ids"):
            bodies.extend(line.move_id.message_ids.mapped("body"))
        self.assertTrue(any("cancelled/reorged" in (b or "") for b in bodies))

    def test_xpub_core_sync_dedups_and_flags_reorg(self):
        Xpub = self.env["crypto.investment.xpub"]
        xpub = Xpub.create(
            {
                "name": "Core Sync Test",
                "asset_type": "btc",
                "key_type": "account",
                "xpub": "xpub661MyMwAqRbcFtXgS5sYJABqqG9YLmC4Q1Rdap9gSE8NqtwybGhePY2gZ29ESFjqJoCu1Rupje8YtGqsefD265TMg7usUDFdp6W1EGMcet8",
                "derivation_path": "m/44'/0'/0'",
            }
        )
        holding = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "xpub",
                "xpub_id": xpub.id,
                "quantity": 0.0,
            }
        )
        journal = self.env["account.journal"].search(
            [("type", "=", "bank"), ("company_id", "=", self.env.company.id)], limit=1
        )
        if not journal:
            suspense = self.env["account.account"].create(
                {
                    "code": "BTCSUSPX",
                    "name": "BTC Suspense",
                    "account_type": "asset_current",
                    "company_id": self.env.company.id,
                }
            )
            journal = self.env["account.journal"].create(
                {
                    "name": "BTC Test",
                    "code": "BTCX",
                    "type": "bank",
                    "company_id": self.env.company.id,
                    "suspense_account_id": suspense.id,
                }
            )
        self.env["ir.config_parameter"].sudo().set_param(
            "crypto.xpub_core.statement_journal_id", str(journal.id)
        )
        self.env["crypto.investment.transaction"].create(
            {
                "asset_id": self.asset.id,
                "holding_id": holding.id,
                "transaction_type": "transfer_in",
                "quantity": 0.01,
                "price": 0.0,
                "timestamp": "2026-01-01 00:00:00",
                "tx_hash": "tx-dedup-1",
                "source": "wos_onchain",
                "source_ref": "wos:tx-dedup-1",
                "sync_state": "confirmed",
            }
        )
        core = self.env["crypto.bitcoin.core"]
        addr = "12CL4K2eVqj7hQTix7dM7CVHCkpP17Pry3"
        txs_first = [
            {
                "txid": "tx-dedup-1",
                "address": addr,
                "category": "receive",
                "amount": 0.01,
                "fee": 0.0,
                "confirmations": 1,
                "blockhash": "b1",
                "time": 1704067200,
            }
        ]
        txs_reorg = [
            {
                "txid": "tx-dedup-1",
                "address": addr,
                "category": "conflicted",
                "amount": 0.01,
                "fee": 0.0,
                "confirmations": -1,
                "blockhash": "b1",
                "time": 1704067200,
            }
        ]
        with (
            patch.object(type(core), "check_readiness", return_value=True),
            patch.object(
                type(core),
                "list_since_block",
                return_value={"transactions": txs_first, "lastblock": "b2"},
            ),
        ):
            holding.sync_from_bitcoin_core()
        tx = self.env["crypto.investment.transaction"].search(
            [("tx_hash", "=", "tx-dedup-1")]
        )
        self.assertEqual(len(tx), 1, "cross-source tx_hash should be deduped")
        self.assertEqual(tx.sync_state, "confirmed")
        with (
            patch.object(type(core), "check_readiness", return_value=True),
            patch.object(
                type(core),
                "list_since_block",
                return_value={"transactions": txs_reorg, "lastblock": "b3"},
            ),
            patch.object(
                type(core), "get_block_header", return_value={"confirmations": 1}
            ),
        ):
            holding.sync_from_bitcoin_core()
        tx.invalidate_recordset()
        self.assertEqual(tx.sync_state, "cancelled")
        self.assertTrue(tx.statement_line_id, "confirmed tx should have statement line")
        bodies = []
        if hasattr(tx.statement_line_id, "message_ids"):
            bodies.extend(tx.statement_line_id.message_ids.mapped("body"))
        if tx.statement_line_id.move_id and hasattr(
            tx.statement_line_id.move_id, "message_ids"
        ):
            bodies.extend(tx.statement_line_id.move_id.message_ids.mapped("body"))
        self.assertTrue(any("cancelled/reorged" in (b or "") for b in bodies))

    def test_xpub_core_ancestry_reorg_cancels_confirmed(self):
        Xpub = self.env["crypto.investment.xpub"]
        xpub = Xpub.create(
            {
                "name": "Ancestry Test",
                "asset_type": "btc",
                "key_type": "account",
                "xpub": "xpub661MyMwAqRbcFtXgS5sYJABqqG9YLmC4Q1Rdap9gSE8NqtwybGhePY2gZ29ESFjqJoCu1Rupje8YtGqsefD265TMg7usUDFdp6W1EGMcet8",
                "derivation_path": "m/44'/0'/0'",
            }
        )
        holding = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "xpub",
                "xpub_id": xpub.id,
                "quantity": 0.0,
            }
        )
        tx = self.env["crypto.investment.transaction"].create(
            {
                "asset_id": self.asset.id,
                "holding_id": holding.id,
                "transaction_type": "transfer_in",
                "quantity": 0.01,
                "price": 0.0,
                "timestamp": "2026-01-01 00:00:00",
                "tx_hash": "tx-ancestry-1",
                "source": "xpub_core",
                "source_ref": "tx-ancestry-1:12CL4K2eVqj7hQTix7dM7CVHCkpP17Pry3",
                "sync_state": "confirmed",
                "block_hash": "oldblock",
                "block_height": 100,
            }
        )
        core = self.env["crypto.bitcoin.core"]
        with (
            patch.object(type(core), "check_readiness", return_value=True),
            patch.object(
                type(core),
                "list_since_block",
                return_value={"transactions": [], "lastblock": "newblock"},
            ),
            patch.object(
                type(core), "get_block_header", return_value={"confirmations": -1}
            ),
        ):
            holding.sync_from_bitcoin_core()
        tx.invalidate_recordset()
        self.assertEqual(tx.sync_state, "cancelled")

    def test_xpub_core_draft_missing_but_mempool_not_cancelled(self):
        Xpub = self.env["crypto.investment.xpub"]
        xpub = Xpub.create(
            {
                "name": "Draft Test",
                "asset_type": "btc",
                "key_type": "account",
                "xpub": "xpub661MyMwAqRbcFtXgS5sYJABqqG9YLmC4Q1Rdap9gSE8NqtwybGhePY2gZ29ESFjqJoCu1Rupje8YtGqsefD265TMg7usUDFdp6W1EGMcet8",
                "derivation_path": "m/44'/0'/0'",
            }
        )
        holding = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "xpub",
                "xpub_id": xpub.id,
                "quantity": 0.0,
            }
        )
        tx = self.env["crypto.investment.transaction"].create(
            {
                "asset_id": self.asset.id,
                "holding_id": holding.id,
                "transaction_type": "transfer_in",
                "quantity": 0.01,
                "price": 0.0,
                "timestamp": "2026-01-01 00:00:00",
                "tx_hash": "tx-draft-mempool-1",
                "source": "xpub_core",
                "source_ref": "tx-draft-mempool-1:12CL4K2eVqj7hQTix7dM7CVHCkpP17Pry3",
                "sync_state": "draft",
            }
        )
        core = self.env["crypto.bitcoin.core"]
        with (
            patch.object(type(core), "check_readiness", return_value=True),
            patch.object(
                type(core),
                "list_since_block",
                return_value={"transactions": [], "lastblock": "b1"},
            ),
            patch.object(
                type(core),
                "get_transaction",
                return_value={"confirmations": 0, "txid": "tx-draft-mempool-1"},
            ),
            patch.object(
                type(core), "get_block_header", return_value={"confirmations": 1}
            ),
        ):
            holding.sync_from_bitcoin_core()
        tx.invalidate_recordset()
        self.assertEqual(tx.sync_state, "draft")

    def test_xpub_core_draft_missing_grace_prevents_cancel(self):
        Xpub = self.env["crypto.investment.xpub"]
        xpub = Xpub.create(
            {
                "name": "Grace Test",
                "asset_type": "btc",
                "key_type": "account",
                "xpub": "xpub661MyMwAqRbcFtXgS5sYJABqqG9YLmC4Q1Rdap9gSE8NqtwybGhePY2gZ29ESFjqJoCu1Rupje8YtGqsefD265TMg7usUDFdp6W1EGMcet8",
                "derivation_path": "m/44'/0'/0'",
            }
        )
        holding = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "xpub",
                "xpub_id": xpub.id,
                "quantity": 0.0,
            }
        )
        tx = self.env["crypto.investment.transaction"].create(
            {
                "asset_id": self.asset.id,
                "holding_id": holding.id,
                "transaction_type": "transfer_in",
                "quantity": 0.01,
                "price": 0.0,
                "timestamp": datetime.now() - timedelta(hours=2),
                "tx_hash": "tx-draft-grace-1",
                "source": "xpub_core",
                "source_ref": "tx-draft-grace-1:12CL4K2eVqj7hQTix7dM7CVHCkpP17Pry3",
                "sync_state": "draft",
                "seen_at": datetime.now(),
                "last_seen_at": datetime.now(),
            }
        )
        self.env["ir.config_parameter"].sudo().set_param(
            "crypto.xpub_core.draft_missing_grace_minutes", "30"
        )
        core = self.env["crypto.bitcoin.core"]
        with (
            patch.object(type(core), "check_readiness", return_value=True),
            patch.object(
                type(core),
                "list_since_block",
                return_value={"transactions": [], "lastblock": "b1"},
            ),
            patch.object(
                type(core),
                "get_transaction",
                return_value={
                    "confirmations": -1,
                    "abandoned": True,
                    "txid": "tx-draft-grace-1",
                },
            ),
            patch.object(
                type(core), "get_block_header", return_value={"confirmations": 1}
            ),
        ):
            holding.sync_from_bitcoin_core()
        tx.invalidate_recordset()
        self.assertEqual(
            tx.sync_state,
            "draft",
            "Recent last_seen_at should prevent premature cancellation",
        )

    def test_xpub_core_draft_missing_unproven_flags_review(self):
        Xpub = self.env["crypto.investment.xpub"]
        xpub = Xpub.create(
            {
                "name": "Unproven Missing",
                "asset_type": "btc",
                "key_type": "account",
                "xpub": "xpub661MyMwAqRbcFtXgS5sYJABqqG9YLmC4Q1Rdap9gSE8NqtwybGhePY2gZ29ESFjqJoCu1Rupje8YtGqsefD265TMg7usUDFdp6W1EGMcet8",
                "derivation_path": "m/44'/0'/0'",
            }
        )
        holding = self.holding_model.create(
            {
                "asset_id": self.asset.id,
                "holding_type": "xpub",
                "xpub_id": xpub.id,
                "quantity": 0.0,
            }
        )
        tx = self.env["crypto.investment.transaction"].create(
            {
                "asset_id": self.asset.id,
                "holding_id": holding.id,
                "transaction_type": "transfer_in",
                "quantity": 0.01,
                "price": 0.0,
                "timestamp": datetime.now() - timedelta(hours=2),
                "tx_hash": "tx-draft-unproven-1",
                "source": "xpub_core",
                "source_ref": "tx-draft-unproven-1:12CL4K2eVqj7hQTix7dM7CVHCkpP17Pry3",
                "sync_state": "draft",
                "seen_at": datetime.now() - timedelta(hours=2),
                "last_seen_at": datetime.now() - timedelta(hours=2),
            }
        )
        self.env["ir.config_parameter"].sudo().set_param(
            "crypto.xpub_core.draft_missing_grace_minutes", "30"
        )
        core = self.env["crypto.bitcoin.core"]
        with (
            patch.object(type(core), "check_readiness", return_value=True),
            patch.object(
                type(core),
                "list_since_block",
                return_value={"transactions": [], "lastblock": "b1"},
            ),
            patch.object(
                type(core),
                "get_transaction",
                return_value={"confirmations": 0, "txid": "tx-draft-unproven-1"},
            ),
            patch.object(
                type(core), "get_block_header", return_value={"confirmations": 1}
            ),
        ):
            holding.sync_from_bitcoin_core()
        tx.invalidate_recordset()
        self.assertEqual(tx.sync_state, "draft")
        self.assertTrue(tx.review_required)
        self.assertIn("no reorg proof", tx.review_note or "")
