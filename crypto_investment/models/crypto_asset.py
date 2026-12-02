# -*- coding: utf-8 -*-
from odoo import fields, models, api


class CryptoInvestmentAsset(models.Model):
    _name = 'crypto.investment.asset'
    _description = 'Crypto Investment Asset'

    name = fields.Char(string='Asset Name', required=True)
    symbol = fields.Char(string='Symbol', required=True, help="e.g., BTC, ETH, ADA")
    coin_id = fields.Char(string='CoinGecko ID', help="CoinGecko API identifier")

    # Asset type and blockchain info
    asset_type = fields.Selection([
        ('crypto', 'Cryptocurrency'),
        ('token', 'Token'),
        ('nft', 'NFT')
    ], string='Asset Type', default='crypto', required=True)

    blockchain = fields.Char(string='Blockchain', help="e.g., Bitcoin, Ethereum, Solana")

    # Pricing information
    current_price = fields.Float(string='Current Price (USD)', digits=(16, 8))
    market_cap = fields.Float(string='Market Cap (USD)')
    last_price_update = fields.Datetime(string='Last Price Update')

    # Holdings and transactions
    holding_ids = fields.One2many('crypto.investment.holding', 'asset_id', string='Holdings')
    transaction_ids = fields.One2many('crypto.investment.transaction', 'asset_id', string='Transactions')

    # Computed fields
    total_holdings = fields.Float(string='Total Holdings', compute='_compute_totals', store=True)
    total_value = fields.Float(string='Total Value (USD)', compute='_compute_totals', store=True)
    avg_cost = fields.Float(string='Average Cost (USD)', compute='_compute_avg_cost', store=True)

    @api.depends('holding_ids.quantity', 'holding_ids.asset_id')
    def _compute_totals(self):
        """Compute total holdings and value"""
        for record in self:
            total_quantity = sum(record.holding_ids.mapped('quantity'))
            record.total_holdings = total_quantity
            record.total_value = total_quantity * record.current_price

    @api.depends('transaction_ids.quantity', 'transaction_ids.price', 'transaction_ids.transaction_type')
    def _compute_avg_cost(self):
        """Compute average cost basis using FIFO"""
        for record in self:
            # This will be implemented with proper cost basis calculation
            # For now, just a placeholder
            record.avg_cost = 0.0