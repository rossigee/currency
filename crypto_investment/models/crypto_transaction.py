from odoo import fields, models, api, _
from odoo.exceptions import UserError


class CryptoInvestmentTransaction(models.Model):
    _name = 'crypto.investment.transaction'
    _description = 'Crypto Investment Transaction'
    _order = 'timestamp desc'
    _sql_constraints = [
        (
            'source_ref_uniq',
            'unique(source, source_ref)',
            'Crypto transaction source reference must be unique per source.',
        ),
    ]

    name = fields.Char(string='Transaction ID', compute='_compute_name', store=True)
    asset_id = fields.Many2one('crypto.investment.asset', string='Asset', required=True)

    # Transaction details
    transaction_type = fields.Selection([
        ('buy', 'Buy'),
        ('sell', 'Sell'),
        ('transfer_in', 'Transfer In'),
        ('transfer_out', 'Transfer Out'),
        ('staking', 'Staking Reward'),
        ('airdrop', 'Airdrop'),
        ('fork', 'Fork'),
        ('mining', 'Mining Reward'),
        ('fee', 'Fee')
    ], string='Transaction Type', required=True)

    timestamp = fields.Datetime(string='Timestamp', required=True, default=fields.Datetime.now)
    quantity = fields.Float(string='Quantity', digits=(16, 8), required=True)
    price = fields.Float(string='Price (USD)', digits=(16, 8))
    fee = fields.Float(string='Fee', digits=(16, 8), help="Transaction fee in USD")

    # Source information
    holding_id = fields.Many2one('crypto.investment.holding', string='Holding')
    exchange_id = fields.Many2one('res.partner', string='Exchange')
    wallet_address = fields.Char(string='Wallet Address')

    # External references
    tx_hash = fields.Char(string='Transaction Hash', help="Blockchain transaction hash", index=True)
    source = fields.Selection([
        ('manual', 'Manual'),
        ('xpub_core', 'Bitcoin Core XPUB'),
        ('wos_lightning', 'Wallet of Satoshi Lightning'),
        ('wos_onchain', 'Wallet of Satoshi On-chain'),
        ('exchange', 'Exchange'),
        ('lnd_invoice', 'LND Invoice'),
        ('lnd_payment', 'LND Payment'),
    ], string='Source', default='manual', index=True)
    source_ref = fields.Char(string='Source Reference', index=True,
                             help='Canonical dedup key for imported events (e.g. txid:vout or payment hash).')
    block_height = fields.Integer(string='Block Height', index=True)
    block_hash = fields.Char(string='Block Hash')
    confirmations = fields.Integer(string='Confirmations', default=0)
    seen_at = fields.Datetime(string='First Seen At')
    last_seen_at = fields.Datetime(string='Last Seen At', index=True)
    sync_state = fields.Selection([
        ('draft', 'Draft/Mempool'),
        ('confirmed', 'Confirmed'),
        ('cancelled', 'Cancelled/Reorg'),
    ], string='Sync State', default='confirmed', index=True)
    review_required = fields.Boolean(string='Review Required', default=False, index=True,
                                     help='Set when a cancelled/reorged or anomalous event needs accounting review.')
    review_note = fields.Text(string='Review Note')
    raw_payload = fields.Text(string='Raw Payload', groups='base.group_system')
    block_explorer_url = fields.Char(string='Block Explorer URL', compute='_compute_block_explorer_url')

    # Accounting integration
    journal_entry_id = fields.Many2one('account.move', string='Journal Entry',
                                     help="Linked Odoo journal entry")
    statement_line_id = fields.Many2one('account.bank.statement.line', string='Bank Statement Line',
                                       help="Bank statement line created for BTC/bank journal reconciliation")
    account_id = fields.Many2one('account.account', string='Account')

    # Computed fields
    total_value = fields.Float(string='Total Value (USD)', compute='_compute_total_value', store=True)
    net_cost = fields.Float(string='Net Cost (USD)', compute='_compute_net_cost', store=True)

    # Notes and tags
    notes = fields.Text(string='Notes')
    tags = fields.Many2many('crypto.investment.tag', string='Tags')

    # =============================================================================
    # Event-driven automation
    # =============================================================================

    @api.model_create_multi
    def create(self, vals_list):
        """On transaction creation, trigger P&L recalculation for holding"""
        records = super().create(vals_list)
        for record in records:
            if record.holding_id:
                record.holding_id.calculate_transaction_pnl()
        return records

    def unlink(self):
        """On transaction deletion, trigger P&L recalculation for holding"""
        holdings = self.mapped('holding_id')
        result = super().unlink()
        for holding in holdings:
            if holding.exists():
                holding.calculate_transaction_pnl()
        return result

    # =============================================================================
    # Computed fields
    # =============================================================================

    @api.depends('tx_hash', 'asset_id.blockchain')
    def _compute_name(self):
        """Compute transaction name"""
        for record in self:
            if record.tx_hash:
                # Truncate hash for display
                short_hash = record.tx_hash[:8] + "..." + record.tx_hash[-8:] if len(record.tx_hash) > 16 else record.tx_hash
                record.name = f"{record.asset_id.symbol} - {short_hash}"
            else:
                record.name = f"{record.asset_id.symbol} - {record.transaction_type} - {record.timestamp.date()}"

    @api.depends('quantity', 'price')
    def _compute_total_value(self):
        """Compute total transaction value"""
        for record in self:
            record.total_value = abs(record.quantity) * record.price

    @api.depends('total_value', 'fee', 'transaction_type')
    def _compute_net_cost(self):
        """Compute net cost including fees"""
        for record in self:
            if record.transaction_type in ['buy', 'transfer_in']:
                record.net_cost = record.total_value + record.fee
            elif record.transaction_type in ['sell', 'transfer_out']:
                record.net_cost = record.total_value - record.fee
            else:
                record.net_cost = record.total_value

    @api.depends('tx_hash', 'asset_id.blockchain', 'source')
    def _compute_block_explorer_url(self):
        """Generate block explorer URL for on-chain transactions only."""
        for record in self:
            if record.source in ('wos_lightning', 'lnd_invoice', 'lnd_payment'):
                record.block_explorer_url = ""
                continue
            if record.tx_hash and record.asset_id.blockchain:
                chain = (record.asset_id.blockchain or '').lower()
                if chain == 'bitcoin':
                    record.block_explorer_url = f"https://blockchain.com/btc/tx/{record.tx_hash}"
                elif chain == 'ethereum':
                    record.block_explorer_url = f"https://etherscan.io/tx/{record.tx_hash}"
                else:
                    record.block_explorer_url = ""
            else:
                record.block_explorer_url = ""

    @api.model
    def create_from_blockchain(self, tx_data):
        """Create transaction record from blockchain API data"""
        # This method will be used by the balance monitoring system
        # to auto-import transactions from block explorers
        return self.create({
            'asset_id': tx_data.get('asset_id'),
            'transaction_type': tx_data.get('type'),
            'timestamp': tx_data.get('timestamp'),
            'quantity': tx_data.get('quantity'),
            'price': tx_data.get('price', 0),
            'fee': tx_data.get('fee', 0),
            'tx_hash': tx_data.get('tx_hash'),
            'wallet_address': tx_data.get('address'),
            'holding_id': tx_data.get('holding_id'),
        })

    def _statement_line_amount(self):
        """Return signed bank-statement amount in asset units."""
        self.ensure_one()
        amount = abs(self.quantity)
        if self.transaction_type in ('sell', 'transfer_out', 'fee'):
            return -amount
        return amount

    def create_bank_statement_line(self, journal, counterpart_account=None):
        """Create a bank statement line for BTC journal reconciliation.

        Idempotent by source_ref/tx_hash+journal. Only confirmed transactions
        emit statement lines; mempool drafts and cancelled/reorged transactions
        do not.
        """
        self.ensure_one()
        if self.statement_line_id:
            return self.statement_line_id
        if self.sync_state == 'cancelled':
            raise UserError(_("Cancelled/reorged transactions cannot create statement lines."))
        if self.sync_state == 'draft':
            raise UserError(_("Mempool draft transactions must be confirmed before creating statement lines."))

        if not journal or journal.type != 'bank':
            raise UserError(_("A bank journal is required to create a statement line."))

        dedup_domain = [('id', '!=', self.id), ('statement_line_id', '!=', False)]
        if self.source_ref:
            existing = self.search(dedup_domain + [('source_ref', '=', self.source_ref), ('source', '=', self.source)])
        elif self.tx_hash:
            existing = self.search(dedup_domain + [('tx_hash', '=', self.tx_hash)])
        else:
            existing = self.browse()
        for tx in existing:
            line = tx.statement_line_id
            line_journal = line.journal_id or line.move_id.journal_id
            if line_journal.id == journal.id:
                self.statement_line_id = line.id
                return line
        # Cross-source on-chain dedup: same tx_hash from different on-chain source
        # should not create a second statement line.
        if self.tx_hash and self.source in ('xpub_core', 'wos_onchain'):
            cross = self.search([
                ('id', '!=', self.id),
                ('tx_hash', '=', self.tx_hash),
                ('source', 'in', ['xpub_core', 'wos_onchain']),
                ('statement_line_id', '!=', False),
            ])
            for tx in cross:
                line = tx.statement_line_id
                line_journal = line.journal_id or line.move_id.journal_id
                if line_journal.id == journal.id:
                    self.statement_line_id = line.id
                    return line

        amount = self._statement_line_amount()
        if not amount:
            raise UserError(_("Cannot create a statement line for a zero-amount transaction."))

        payment_ref = self.name or self.tx_hash or _('Crypto transaction')
        if self.tx_hash and self.tx_hash not in payment_ref:
            payment_ref = '%s [%s]' % (payment_ref, self.tx_hash[:16])
        vals = {
            'journal_id': journal.id,
            'date': self.timestamp.date() if self.timestamp else fields.Date.context_today(self),
            'payment_ref': payment_ref[:255],
            'amount': amount,
        }
        if counterpart_account:
            vals['counterpart_account_id'] = counterpart_account.id

        journal_currency = journal.currency_id or self.env.company.currency_id
        asset_currency = False
        if self.asset_id and self.asset_id.symbol:
            symbol = self.asset_id.symbol.upper()
            if symbol == 'BTC':
                asset_currency = self.env.ref('base.BTC', raise_if_not_found=False)
        if asset_currency and journal_currency != asset_currency:
            vals['foreign_currency_id'] = asset_currency.id
            vals['amount_currency'] = amount

        line = self.env['account.bank.statement.line'].create(vals)
        self.statement_line_id = line.id
        return line


class CryptoInvestmentTag(models.Model):
    _name = 'crypto.investment.tag'
    _description = 'Crypto Investment Transaction Tag'

    name = fields.Char(string='Tag Name', required=True)
    color = fields.Integer(string='Color Index')

    # Usage tracking
    transaction_ids = fields.Many2many('crypto.investment.transaction', string='Transactions')
