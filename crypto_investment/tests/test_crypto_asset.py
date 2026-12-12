from psycopg2 import IntegrityError

from odoo.tests.common import TransactionCase
from odoo.tools import mute_logger


class TestCryptoAsset(TransactionCase):
    def setUp(self):
        super().setUp()
        self.asset_model = self.env["crypto.investment.asset"]

    def test_create_crypto_asset(self):
        """Test creating a crypto asset"""
        asset = self.asset_model.create(
            {
                "name": "Bitcoin",
                "symbol": "BTC",
                "asset_type": "crypto",
                "blockchain": "Bitcoin",
                "coin_id": "bitcoin",
                "current_price": 45000.0,
            }
        )
        self.assertEqual(asset.name, "Bitcoin")
        self.assertEqual(asset.symbol, "BTC")
        self.assertEqual(asset.asset_type, "crypto")
        self.assertEqual(asset.blockchain, "Bitcoin")

    def test_asset_requires_name(self):
        """Test that asset creation requires a name"""
        with (
            mute_logger("odoo.sql_db"),
            self.assertRaises(IntegrityError),
            self.env.cr.savepoint(),
        ):
            self.asset_model.create({"symbol": "BTC", "asset_type": "crypto"})

    def test_asset_requires_symbol(self):
        """Test that asset creation requires a symbol"""
        with (
            mute_logger("odoo.sql_db"),
            self.assertRaises(IntegrityError),
            self.env.cr.savepoint(),
        ):
            self.asset_model.create({"name": "Bitcoin", "asset_type": "crypto"})

    def test_create_token_asset(self):
        """Test creating an ERC-20 token"""
        asset = self.asset_model.create(
            {
                "name": "Ethereum",
                "symbol": "ETH",
                "asset_type": "token",
                "blockchain": "Ethereum",
                "coin_id": "ethereum",
                "current_price": 2500.0,
            }
        )
        self.assertEqual(asset.asset_type, "token")
        self.assertEqual(asset.symbol, "ETH")

    def test_asset_total_holdings_computed(self):
        """Test that total holdings are computed from holdings"""
        asset = self.asset_model.create(
            {
                "name": "Bitcoin",
                "symbol": "BTC",
                "asset_type": "crypto",
                "blockchain": "Bitcoin",
                "current_price": 50000.0,
            }
        )
        holding_model = self.env["crypto.investment.holding"]
        holding_model.create(
            {
                "asset_id": asset.id,
                "holding_type": "manual",
                "quantity": 1.5,
                "location": "Hardware Wallet",
            }
        )
        holding_model.create(
            {
                "asset_id": asset.id,
                "holding_type": "manual",
                "quantity": 0.5,
                "location": "Hardware Wallet 2",
            }
        )
        asset.flush_model()
        asset.invalidate_model()
        self.assertEqual(asset.total_holdings, 2.0)

    def test_asset_total_value_computed(self):
        """Test that total value is computed from holdings and current price"""
        asset = self.asset_model.create(
            {
                "name": "Bitcoin",
                "symbol": "BTC",
                "asset_type": "crypto",
                "blockchain": "Bitcoin",
                "current_price": 50000.0,
            }
        )
        holding_model = self.env["crypto.investment.holding"]
        holding_model.create(
            {
                "asset_id": asset.id,
                "holding_type": "manual",
                "quantity": 2.0,
                "location": "Hardware Wallet",
            }
        )
        asset.flush_model()
        asset.invalidate_model()
        self.assertEqual(asset.total_value, 100000.0)

    def test_asset_price_update(self):
        """Test updating asset price"""
        asset = self.asset_model.create(
            {
                "name": "Bitcoin",
                "symbol": "BTC",
                "asset_type": "crypto",
                "blockchain": "Bitcoin",
                "current_price": 45000.0,
            }
        )
        asset.write({"current_price": 55000.0})
        self.assertEqual(asset.current_price, 55000.0)

    def test_multiple_assets_same_blockchain(self):
        """Test creating multiple assets on same blockchain"""
        eth = self.asset_model.create(
            {
                "name": "Ethereum",
                "symbol": "ETH",
                "asset_type": "crypto",
                "blockchain": "Ethereum",
                "current_price": 2500.0,
            }
        )
        usdc = self.asset_model.create(
            {
                "name": "USD Coin",
                "symbol": "USDC",
                "asset_type": "token",
                "blockchain": "Ethereum",
                "current_price": 1.0,
            }
        )
        self.assertEqual(eth.blockchain, "Ethereum")
        self.assertEqual(usdc.blockchain, "Ethereum")
        self.assertNotEqual(eth.symbol, usdc.symbol)
