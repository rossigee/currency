# -*- coding: utf-8 -*-
from datetime import datetime, timezone

from odoo import fields, models, api
from odoo.tools import ormcache
from .crypto_config import get_gap_limit
import logging

_logger = logging.getLogger(__name__)


def _core_tx_datetime(value):
    """Convert a Bitcoin Core ``time`` value to a naive UTC datetime.

    ``listsinceblock`` returns a Unix epoch integer, while older callers/tests
    may supply an Odoo datetime string. Datetime fields store naive UTC, so
    strip the timezone after converting epochs.
    """
    if value is None or value == '' or isinstance(value, bool):
        return datetime.now(timezone.utc).replace(tzinfo=None)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc).replace(tzinfo=None)
    try:
        return fields.Datetime.to_datetime(value)
    except (TypeError, ValueError):
        if isinstance(value, str):
            try:
                return datetime.fromtimestamp(float(value), tz=timezone.utc).replace(tzinfo=None)
            except (ValueError, OverflowError, OSError):
                pass
        return datetime.now(timezone.utc).replace(tzinfo=None)


class CryptoInvestmentHolding(models.Model):
    _name = 'crypto.investment.holding'
    _description = 'Crypto Investment Holding'

    name = fields.Char(string='Holding Name', compute='_compute_name', store=True)
    asset_id = fields.Many2one('crypto.investment.asset', string='Asset', required=True)

    # Holding type (manual vs XPUB-derived)
    holding_type = fields.Selection([
        ('manual', 'Manual Entry'),
        ('xpub', 'XPUB Monitored'),
        ('exchange', 'Exchange Balance')
    ], string='Holding Type', default='manual', required=True)

    # Location/source information
    location = fields.Char(string='Location', help="e.g., Hardware Wallet, Exchange, Personal Wallet")
    wallet_address = fields.Char(string='Wallet Address', help="For manual verification")
    exchange_id = fields.Many2one('res.partner', string='Exchange', help="If held on an exchange")

    # Quantity and value
    quantity = fields.Float(string='Quantity', digits=(16, 8), required=True)
    cost_basis = fields.Float(string='Cost Basis (USD)', digits=(16, 8))
    current_value = fields.Float(string='Current Value (USD)', compute='_compute_current_value', store=True)

    # XPUB link (for XPUB-monitored holdings)
    xpub_id = fields.Many2one('crypto.investment.xpub', string='XPUB',
                             help="Linked XPUB for automatic monitoring")
    xpub_address_index = fields.Integer(string='XPUB Address Index',
                                      help="Specific address index within the XPUB derivation")

    # Accounting integration
    account_id = fields.Many2one('account.account', string='Asset Account',
                               help="Odoo account for this holding")

    # Owner and notes
    owner_id = fields.Many2one('res.partner', string='Owner')
    notes = fields.Text(string='Notes')

    # Computed fields
    unrealized_pnl = fields.Float(string='Unrealized P&L (USD)', compute='_compute_pnl', store=True)
    pnl_percentage = fields.Float(string='P&L %', compute='_compute_pnl', store=True)

    # Transaction relationships
    transaction_ids = fields.One2many('crypto.investment.transaction', 'holding_id', string='Transactions')

    # =============================================================================
    # Event-driven automation - triggered on record create/write
    # =============================================================================

    @api.model_create_multi
    def create(self, vals_list):
        """On creation of XPUB-monitored holding, trigger balance scan"""
        records = super().create(vals_list)
        # Trigger balance update for new XPUB holdings
        for record in records:
            if record.holding_type == 'xpub' and record.xpub_id:
                record.update_from_xpub_scan()
        return records

    def write(self, vals):
        """On XPUB or quantity change, trigger appropriate updates"""
        # Track if xpub_id is being changed
        xpub_changed = 'xpub_id' in vals
        quantity_changed = 'quantity' in vals

        result = super().write(vals)

        # Trigger balance scan if XPUB link changed
        if xpub_changed:
            for record in self.filtered(lambda r: r.holding_type == 'xpub' and r.xpub_id):
                record.update_from_xpub_scan()

        # Trigger P&L recalculation if cost_basis changed
        if ('cost_basis' in vals or 'quantity' in vals) and not self.env.context.get('skip_pnl_recalc'):
            for record in self.filtered(lambda r: r.transaction_ids):
                record.calculate_transaction_pnl()

        return result

    # =============================================================================
    # Computed fields
    # =============================================================================

    @api.depends('asset_id.name', 'location', 'holding_type')
    def _compute_name(self):
        """Compute holding name"""
        for record in self:
            if record.asset_id and record.location:
                record.name = f"{record.asset_id.name} - {record.location}"
            elif record.asset_id:
                record.name = record.asset_id.name
            else:
                record.name = "Unnamed Holding"

    @api.depends('quantity', 'asset_id.current_price')
    def _compute_current_value(self):
        """Compute current value"""
        for record in self:
            record.current_value = record.quantity * record.asset_id.current_price

    @api.depends('current_value', 'cost_basis')
    def _compute_pnl(self):
        """Compute unrealized P&L"""
        for record in self:
            if record.cost_basis and record.cost_basis > 0:
                record.unrealized_pnl = record.current_value - record.cost_basis
                record.pnl_percentage = (record.unrealized_pnl / record.cost_basis) * 100
            else:
                record.unrealized_pnl = 0.0
                record.pnl_percentage = 0.0

    def update_from_xpub_scan(self):
        """
        Update holding balances from XPUB address scanning
        This queries real blockchain APIs for current balances
        """
        for record in self:
            if record.holding_type != 'xpub' or not record.xpub_id:
                continue

            try:
                # Get all known addresses from XPUB
                addresses = record.xpub_id.get_all_known_addresses()

                total_balance = 0.0
                asset_type = record.xpub_id.asset_type

                # Query blockchain APIs for real balances
                for addr in addresses:
                    address = addr.get('address')
                    if not address:
                        continue

                    try:
                        if asset_type == 'btc':
                            result = self.env['crypto.blockchain.api'].get_btc_balance(address)
                            if result.get('success'):
                                # Use confirmed balance for holdings
                                total_balance += result.get('confirmed_balance', 0)
                        elif asset_type == 'eth':
                            result = self.env['crypto.blockchain.api'].get_eth_balance(address)
                            if result.get('success'):
                                total_balance += result.get('balance', 0)
                        # Add other asset types as needed

                    except Exception as addr_error:
                        _logger.warning(f"Error getting balance for address {address}: {str(addr_error)}")
                        continue

                # Update the holding quantity with real blockchain data
                if total_balance >= 0:  # Allow zero balance
                    record.quantity = total_balance
                    _logger.info(f"Updated {record.name} balance to {total_balance} from blockchain")

            except Exception as e:
                _logger.error(f"Failed to update holding {record.name} from XPUB: {str(e)}")

    def refresh_xpub_balance(self):
        """
        Manually refresh balance from blockchain.
        Called automatically on XPUB link change via event-driven trigger.
        """
        self.ensure_one()
        if self.holding_type != 'xpub' or not self.xpub_id:
            return
        self.update_from_xpub_scan()

    def refresh_xpub_transactions(self):
        """
        Manually fetch transactions from blockchain.
        Called automatically on holding create/write via event-driven trigger.
        """
        self.ensure_one()
        if self.holding_type != 'xpub' or not self.xpub_id:
            return
        self.fetch_xpub_transactions()

    def refresh_pnl(self):
        """
        Manually recalculate P&L from transactions.
        Called automatically on transaction create/delete via event-driven trigger.
        """
        self.ensure_one()
        self.calculate_transaction_pnl()

    @api.model
    def scheduled_xpub_balance_update(self):
        """
        [DEPRECATED] Scheduled job - kept for backward compatibility.
        Prefer event-driven refresh via create/write triggers.
        """
        xpub_holdings = self.search([('holding_type', '=', 'xpub'), ('xpub_id', '!=', False)])
        for holding in xpub_holdings:
            holding.update_from_xpub_scan()

    def fetch_xpub_transactions(self):
        """Fetch transactions from blockchain for XPUB-derived addresses"""
        for record in self:
            if record.holding_type != 'xpub' or not record.xpub_id:
                continue

            try:
                addresses = record.xpub_id.get_all_known_addresses()
                asset_type = record.xpub_id.asset_type
                asset = record.asset_id

                for addr in addresses:
                    address = addr.get('address')
                    if not address:
                        continue

                    try:
                        if asset_type == 'btc':
                            result = self.env['crypto.blockchain.api'].get_btc_transactions(address)
                            if result.get('success'):
                                for tx in result.get('transactions', []):
                                    # Check if transaction already exists
                                    existing = self.env['crypto.investment.transaction'].search([
                                        ('tx_hash', '=', tx.get('tx_hash')),
                                        ('asset_id', '=', asset.id)
                                    ], limit=1)
                                    if existing:
                                        continue

                                    # Determine transaction type
                                    tx_type = 'transfer_in'
                                    for out in tx.get('outputs', []):
                                        if out.get('address') == address:
                                            tx_type = 'transfer_in'
                                            break
                                    for inp in tx.get('inputs', []):
                                        if inp.get('address') == address:
                                            tx_type = 'transfer_out'
                                            break

                                    # Calculate quantity
                                    quantity = 0
                                    for out in tx.get('outputs', []):
                                        if out.get('address') == address:
                                            quantity += out.get('value', 0)

                                    self.env['crypto.investment.transaction'].create({
                                        'asset_id': asset.id,
                                        'transaction_type': tx_type,
                                        'timestamp': tx.get('timestamp'),
                                        'quantity': quantity,
                                        'tx_hash': tx.get('tx_hash'),
                                        'wallet_address': address,
                                        'holding_id': record.id,
                                        'fee': tx.get('fees', 0),
                                    })
                                    _logger.info(f"Imported BTC transaction {tx.get('tx_hash')[:16]}...")

                    except Exception as addr_error:
                        _logger.warning(f"Error fetching transactions for {address}: {str(addr_error)}")
                        continue

            except Exception as e:
                _logger.error(f"Failed to fetch transactions for holding {record.name}: {str(e)}")

    @api.model
    def scheduled_fetch_transactions(self):
        """
        [DEPRECATED] Scheduled job - kept for backward compatibility.
        Prefer event-driven refresh via create/write triggers.
        """
        xpub_holdings = self.search([('holding_type', '=', 'xpub'), ('xpub_id', '!=', False)])
        for holding in xpub_holdings:
            holding.fetch_xpub_transactions()

    def calculate_transaction_pnl(self):
        """Calculate P&L from transactions for this holding"""
        self.ensure_one()
        transactions = self.transaction_ids.sorted(key='timestamp')

        total_cost = 0.0
        total_quantity = 0.0
        for tx in transactions:
            if tx.transaction_type in ['buy', 'transfer_in']:
                total_cost += tx.net_cost
                total_quantity += tx.quantity
            elif tx.transaction_type in ['sell', 'transfer_out']:
                total_cost -= (tx.net_cost / tx.quantity) * tx.quantity if tx.quantity > 0 else 0
                total_quantity -= tx.quantity

        # Calculate average cost basis
        if total_quantity > 0:
            avg_cost = total_cost / total_quantity
        else:
            avg_cost = 0

        # Check for significant changes and notify
        if self.current_value > 0 and self.cost_basis > 0:
            pnl_change = ((self.current_value - self.cost_basis) / self.cost_basis) * 100
            if abs(pnl_change) > 10:  # Notify on >10% change
                self._send_pnl_notification(pnl_change)

        # Update cost basis (skip the write hook to avoid infinite recursion)
        self.with_context(skip_pnl_recalc=True).write({'cost_basis': total_cost})
        return {
            'total_cost': total_cost,
            'total_quantity': total_quantity,
            'avg_cost': avg_cost,
        }

    def _send_pnl_notification(self, pnl_percentage):
        """Send notification for significant P&L changes"""
        try:
            self.ensure_one()
            # Create an internal note/message
            body = f"Crypto holding {self.name} has P&L change of {pnl_percentage:.2f}%. Current value: ${self.current_value:.2f}, Cost basis: ${self.cost_basis:.2f}"
            
            # Post to owner's chatter if owner exists
            if self.owner_id and self.owner_id.user_ids:
                for user in self.owner_id.user_ids:
                    self.env['mail.message'].create({
                        'message_type': 'notification',
                        'body': body,
                        'partner_ids': [(6, 0, [self.owner_id.id])],
                        'model': 'crypto.investment.holding',
                        'res_id': self.id,
                    })
        except Exception as e:
            _logger.warning(f"Failed to send P&L notification: {str(e)}")

    @api.model
    def scheduled_update_pnl(self):
        """
        [DEPRECATED] Scheduled job - kept for backward compatibility.
        Prefer event-driven refresh via transaction create/write triggers.
        """
        holdings = self.search([('transaction_ids', '!=', False)])
        for holding in holdings:
            holding.calculate_transaction_pnl()

    # -------------------------------------------------------------------------
    # Bitcoin Core XPUB sync (read-only wallet/watch-only descriptors expected)
    # -------------------------------------------------------------------------

    @api.model
    def cron_sync_xpub_core_transactions(self):
        """Long-poll fallback for XPUB Bitcoin Core sync."""
        holdings = self.search([('holding_type', '=', 'xpub'), ('xpub_id', '!=', False)])
        for holding in holdings:
            try:
                holding.sync_from_bitcoin_core()
            except Exception as e:
                _logger.warning("XPUB Core sync failed for holding %s: %s", holding.id, e)

    def _xpub_core_source_ref(self, txid, address=None):
        base = txid or ''
        if address:
            return f"{txid}:{address}"
        return txid

    def sync_from_bitcoin_core(self, min_confirmations=1):
        """Import on-chain txs from configured Bitcoin Core watch-only wallet.

        Decision: draft in mempool, confirm at >=1 conf, missing after reorg cancel.
        This method is idempotent and read-only against Core.
        """
        self.ensure_one()
        if self.holding_type != 'xpub' or not self.xpub_id:
            return {'imported': 0, 'updated': 0, 'cancelled': 0}
        core = self.env['crypto.bitcoin.core']
        try:
            core.check_readiness(require_wallet=True, required_indexes=['txindex'])
        except Exception as e:
            _logger.warning("Bitcoin Core not ready for XPUB sync: %s", e)
            return {'error': str(e)}

        # Derive known addresses for matching.
        addresses = self.xpub_id.get_all_known_addresses() or []
        if not addresses:
            # derive a first window so we have something to match
            addr_type = self.xpub_id._get_address_type_from_path(self.xpub_id.derivation_path or 'm')
            addresses = self.env['crypto.investment.bip32.utils'].derive_addresses_batch(
                self.xpub_id.xpub, 0, self.xpub_id.gap_limit or get_gap_limit(self.env), False, addr_type
            )
            addresses += self.env['crypto.investment.bip32.utils'].derive_addresses_batch(
                self.xpub_id.xpub, 0, self.xpub_id.gap_limit or get_gap_limit(self.env), True, addr_type
            )
        addr_set = {a.get('address') for a in addresses if a.get('address')}

        since = self.env['ir.config_parameter'].sudo().get_param(
            f'crypto.xpub_core.last_block.{self.id}', default=False
        )
        if since:
            try:
                header = core.get_block_header(since, True)
                if header.get('confirmations', 0) == -1:
                    _logger.warning("XPUB Core sync: last block %s no longer in best chain, resetting checkpoint", since)
                    since = False
                    self.env['ir.config_parameter'].sudo().set_param(f'crypto.xpub_core.last_block.{self.id}', False)
            except Exception as e:
                _logger.warning("XPUB Core sync: could not verify last block %s: %s", since, e)
        res = core.list_since_block(blockhash=since or None, target_confirmations=1, include_watchonly=True, include_removed=True)
        txs = res.get('transactions', []) if isinstance(res, dict) else []
        imported = updated = cancelled = 0
        seen_refs = set()
        for tx in txs:
            txid = tx.get('txid')
            if not txid:
                continue
            address = tx.get('address')
            if addr_set and address and address not in addr_set:
                continue
            category = tx.get('category')
            amount = float(tx.get('amount') or 0.0)
            fee = abs(float(tx.get('fee') or 0.0))
            confirmations = int(tx.get('confirmations') or 0)
            blockhash = tx.get('blockhash')
            blockheight = tx.get('blockheight') or tx.get('blockindex')
            if isinstance(blockheight, int) and blockheight < 0:
                blockheight = 0
            source_ref = self._xpub_core_source_ref(txid, address)
            seen_refs.add(source_ref)

            if category in ('send', 'spend'):
                tx_type = 'transfer_out'
                qty = abs(amount)
            elif category in ('receive', 'immature', 'generate', 'conflicted'):
                # Core reports removed/replaced txs as "conflicted"; keep them
                # in the loop so existing records can be cancelled below.
                tx_type = 'transfer_in'
                qty = abs(amount)
            else:
                continue

            sync_state = 'confirmed' if confirmations >= min_confirmations else 'draft'
            # removed/replaced/reorged txs
            if tx.get('abandoned') or category == 'conflicted' or confirmations < 0:
                sync_state = 'cancelled'

            now = fields.Datetime.now()
            vals = {
                'asset_id': self.asset_id.id,
                'holding_id': self.id,
                'transaction_type': tx_type,
                'timestamp': _core_tx_datetime(tx.get('time')),
                'quantity': qty,
                'price': 0.0,
                'fee': fee,
                'tx_hash': txid,
                'source': 'xpub_core',
                'source_ref': source_ref,
                'block_hash': blockhash,
                'block_height': blockheight or 0,
                'confirmations': confirmations,
                'sync_state': sync_state,
                'seen_at': now,
                'last_seen_at': now,
                'wallet_address': address,
                'notes': f'Imported from Bitcoin Core ({category})',
            }
            existing = self.env['crypto.investment.transaction'].search([
                ('source', '=', 'xpub_core'),
                ('source_ref', '=', source_ref),
            ], limit=1)
            if not existing and txid:
                # Cross-source dedup: WoS on-chain and XPUB Core may see same txid.
                existing = self.env['crypto.investment.transaction'].search([
                    ('tx_hash', '=', txid),
                    ('source', 'in', ['xpub_core', 'wos_onchain']),
                ], limit=1)
            if existing:
                write_vals = {
                    'confirmations': confirmations,
                    'block_hash': blockhash,
                    'block_height': blockheight or 0,
                    'sync_state': sync_state,
                    'last_seen_at': fields.Datetime.now(),
                }
                # A conflicted entry describes the removed tx, not a corrected
                # amount; preserve the original values when cancelling it.
                if sync_state != 'cancelled':
                    write_vals.update({'quantity': qty, 'fee': fee})
                # Preserve original source/source_ref if this was a cross-source match.
                if existing.source == 'xpub_core' and existing.source_ref == source_ref:
                    pass
                became_cancelled = existing.sync_state != 'cancelled' and sync_state == 'cancelled'
                existing.write(write_vals)
                if became_cancelled:
                    self._flag_cancelled_statement_line(existing, reason='Bitcoin Core reported conflicted/reorged transaction')
                updated += 1
                tx_rec = existing
            else:
                tx_rec = self.env['crypto.investment.transaction'].create(vals)
                imported += 1

            if sync_state == 'confirmed' and not tx_rec.statement_line_id:
                self._maybe_create_core_statement_line(tx_rec)

        # Reorg/missing handling: previously draft txs not seen and not confirmed on chain -> cancel.
        lastblock = res.get('lastblock') if isinstance(res, dict) else None
        if lastblock:
            self.env['ir.config_parameter'].sudo().set_param(f'crypto.xpub_core.last_block.{self.id}', lastblock)
        cancelled += self._cancel_missing_xpub_core_drafts(seen_refs)
        cancelled += self._check_confirmed_xpub_core_ancestry()
        return {'imported': imported, 'updated': updated, 'cancelled': cancelled}

    def _flag_cancelled_statement_line(self, tx, reason=''):
        line = tx.statement_line_id
        if not line:
            # Still mark tx for review if cancelled/reorged without statement line.
            if tx.sync_state == 'cancelled' and not tx.review_required:
                tx.write({'review_required': True, 'review_note': reason or 'Cancelled/reorged transaction'})
            return
        try:
            reconciled = bool(getattr(line, 'is_reconciled', False))
            if not reconciled and hasattr(line, 'amount_residual'):
                try:
                    reconciled = abs(line.amount_residual) < 0.00000001 and bool(
                        line.move_id.line_ids.filtered(lambda l: l.reconciled)
                    )
                except Exception:
                    pass
            if reconciled:
                policy = (
                    "Statement line is reconciled; manual accounting review required. "
                    "No automatic reversal/removal performed. Create a correcting entry only after review."
                )
            else:
                policy = (
                    "Statement line is unreconciled; manual review required before removal/reversal. "
                    "No automatic reversal/removal performed."
                )
            body = (
                "Crypto transaction marked cancelled/reorged. "
                "Transaction: %s, tx_hash: %s, reason: %s. %s"
            ) % (tx.display_name, tx.tx_hash or '', reason or 'unknown', policy)
            tx.write({
                'review_required': True,
                'review_note': '%s | reconciled=%s' % (reason or 'cancelled/reorged', reconciled),
            })
            targets = [line]
            move = getattr(line, 'move_id', False)
            if move:
                targets.append(move)
            posted = False
            for target in targets:
                if hasattr(target, 'message_post'):
                    target.message_post(body=body, message_type='comment', subtype_xmlid='mail.mt_note')
                    posted = True
                    break
            if not posted:
                _logger.warning("No message_post target for cancelled statement line tx %s", tx.id)
        except Exception as e:
            _logger.warning("Failed to flag cancelled statement line for tx %s: %s", tx.id, e)

    def _cancel_missing_xpub_core_drafts(self, seen_refs):
        """Cancel drafts when Core reports them missing/conflicted.

        Conservative: only cancel if Core explicitly indicates removal/conflict
        (abandoned/conflicted/confirmations < 0). A draft missing from a
        listsinceblock window but still mempool/unknown to Core is not cancelled.
        A configurable grace period avoids premature cancellation after brief
        visibility gaps.
        """
        drafts = self.env['crypto.investment.transaction'].search([
            ('holding_id', '=', self.id),
            ('source', '=', 'xpub_core'),
            ('sync_state', '=', 'draft'),
        ])
        if not drafts:
            return 0
        ICP = self.env['ir.config_parameter'].sudo()
        try:
            grace_minutes = int(ICP.get_param('crypto.xpub_core.draft_missing_grace_minutes', '30'))
        except Exception:
            grace_minutes = 30
        now = fields.Datetime.now()
        core = self.env['crypto.bitcoin.core']
        cancelled = 0
        for tx in drafts:
            if tx.source_ref and tx.source_ref in seen_refs:
                continue
            if not tx.tx_hash:
                continue
            last_seen = tx.last_seen_at or tx.seen_at or tx.write_date
            age_minutes = ((now - last_seen).total_seconds() / 60.0) if last_seen else None
            if age_minutes is not None and grace_minutes > 0 and age_minutes < grace_minutes:
                continue
            try:
                info = core.get_transaction(tx.tx_hash, include_watchonly=True)
            except Exception:
                # Cannot prove absence/conflict; flag for review if past grace.
                if age_minutes is not None and grace_minutes > 0 and age_minutes >= grace_minutes and not tx.review_required:
                    tx.write({
                        'review_required': True,
                        'review_note': 'Draft missing from Core sync window past grace; gettransaction unavailable; no reorg proof',
                    })
                continue
            confirmations = int(info.get('confirmations') or 0)
            if info.get('abandoned') or confirmations < 0:
                tx.write({'sync_state': 'cancelled', 'confirmations': confirmations})
                self._flag_cancelled_statement_line(tx, reason='Bitcoin Core reported missing/conflicted draft')
                cancelled += 1
            elif confirmations >= 0 and not tx.review_required and age_minutes is not None and grace_minutes > 0 and age_minutes >= grace_minutes:
                tx.write({
                    'review_required': True,
                    'review_note': 'Draft missing from Core sync window past grace; tx still known to Core, no reorg proof',
                })
        return cancelled

    def _check_confirmed_xpub_core_ancestry(self):
        """Cancel confirmed xpub_core txs whose block is no longer in best chain."""
        txs = self.env['crypto.investment.transaction'].search([
            ('holding_id', '=', self.id),
            ('source', '=', 'xpub_core'),
            ('sync_state', '=', 'confirmed'),
            ('block_hash', '!=', False),
        ], order='block_height desc, id desc', limit=50)
        if not txs:
            return 0
        core = self.env['crypto.bitcoin.core']
        cancelled = 0
        for tx in txs:
            try:
                header = core.get_block_header(tx.block_hash, True)
            except Exception:
                continue
            confirmations = int(header.get('confirmations') or 0)
            if confirmations == -1:
                tx.write({'sync_state': 'cancelled', 'confirmations': confirmations})
                self._flag_cancelled_statement_line(tx, reason='Block no longer in best chain (reorg)')
                cancelled += 1
        return cancelled

    def _get_core_statement_journal(self):
        ICP = self.env['ir.config_parameter'].sudo()
        enabled = ICP.get_param('crypto.xpub_core.auto_create_statement_lines', 'True')
        if str(enabled).lower() in ('false', '0', 'no'):
            return self.env['account.journal']
        journal_id = ICP.get_param('crypto.xpub_core.statement_journal_id')
        if journal_id:
            journal = self.env['account.journal'].browse(int(journal_id)).exists()
            if journal and journal.type == 'bank':
                return journal
        code = ICP.get_param('crypto.xpub_core.statement_journal_code', 'BTC')
        journal = self.env['account.journal'].search([('code', '=', code), ('type', '=', 'bank')], limit=1)
        if not journal:
            journal = self.env['account.journal'].search([('name', 'ilike', 'bitcoin'), ('type', '=', 'bank')], limit=1)
        return journal

    def _maybe_create_core_statement_line(self, tx_rec):
        """Create statement line for confirmed Core XPUB tx (idempotent)."""
        if not tx_rec or tx_rec.statement_line_id or tx_rec.sync_state != 'confirmed':
            return False
        journal = self._get_core_statement_journal()
        if not journal:
            return False
        # Only force a counterpart when the holding has an explicit asset
        # account. Falling back to the bank journal's own account makes Odoo
        # reject the entry for having two bank/cash lines.
        counterpart = self.account_id
        try:
            tx_rec.create_bank_statement_line(journal, counterpart_account=counterpart)
            return True
        except Exception as e:
            _logger.warning("Failed to create Core statement line for tx %s: %s", tx_rec.id, e)
            return False