import logging
from datetime import datetime, timedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


class CryptoBitcoinBalanceMonitor(models.Model):
    _name = "crypto.bitcoin.balance.monitor"
    _description = "Bitcoin Balance Monitor"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _rec_name = "name"
    _order = "priority desc, last_alert_date desc"
    name = fields.Char(string="Monitor Name", required=True, tracking=True)
    multisig_wallet_id = fields.Many2one(
        "crypto.bitcoin.multisig.wallet",
        string="Multisig Wallet",
        required=True,
        ondelete="cascade",
    )
    active = fields.Boolean(default=True, tracking=True)
    monitor_type = fields.Selection(
        [
            ("threshold", "Balance Thresholds"),
            ("change", "Balance Changes"),
            ("velocity", "Spending Velocity"),
            ("security", "Security Events"),
        ],
        required=True,
        default="threshold",
    )
    priority = fields.Selection(
        [
            ("low", "Low"),
            ("medium", "Medium"),
            ("high", "High"),
            ("critical", "Critical"),
        ],
        default="medium",
        tracking=True,
    )
    low_threshold = fields.Float(
        string="Low Balance Threshold (BTC)",
        digits=(16, 8),
        help="Alert when balance drops below this amount",
    )
    high_threshold = fields.Float(
        string="High Balance Threshold (BTC)",
        digits=(16, 8),
        help="Alert when balance exceeds this amount",
    )
    critical_threshold = fields.Float(
        string="Critical Threshold (BTC)",
        digits=(16, 8),
        help="Critical alert threshold",
    )
    change_threshold_percent = fields.Float(
        string="Change Threshold (%)", default=10.0, help="Alert on X% balance change"
    )
    change_threshold_absolute = fields.Float(
        string="Absolute Change Threshold (BTC)",
        digits=(16, 8),
        help="Alert on absolute BTC amount change",
    )
    velocity_period_hours = fields.Integer(string="Velocity Period (Hours)", default=24)
    velocity_limit_btc = fields.Float(
        string="Velocity Limit (BTC)",
        digits=(16, 8),
        help="Maximum spending in the specified period",
    )
    current_balance = fields.Float(
        string="Current Balance (BTC)", digits=(16, 8), readonly=True
    )
    previous_balance = fields.Float(
        string="Previous Balance (BTC)", digits=(16, 8), readonly=True
    )
    last_check_date = fields.Datetime(readonly=True)
    last_alert_date = fields.Datetime(readonly=True)
    notify_users_ids = fields.Many2many(
        "res.users",
        string="Notify Users",
        help="Users to notify when alerts are triggered",
    )
    notify_emails = fields.Text(
        string="Additional Email Addresses",
        help="Comma-separated list of additional email addresses",
    )
    email_template_id = fields.Many2one(
        "mail.template",
        string="Email Template",
        domain="[('model', '=', 'crypto.bitcoin.balance.monitor')]",
    )
    alert_frequency_hours = fields.Integer(
        string="Alert Frequency (Hours)",
        default=4,
        help="Minimum hours between repeat alerts for same condition",
    )
    max_alerts_per_day = fields.Integer(default=6)
    alerts_sent_today = fields.Integer(readonly=True)
    balance_history_ids = fields.One2many(
        "crypto.bitcoin.balance.history", "monitor_id", string="Balance History"
    )
    alert_history_ids = fields.One2many(
        "crypto.bitcoin.balance.alert", "monitor_id", string="Alert History"
    )
    total_alerts = fields.Integer(compute="_compute_stats", store=True)
    avg_balance_24h = fields.Float(
        string="24h Average Balance", compute="_compute_stats", store=True
    )
    balance_trend = fields.Selection(
        [
            ("increasing", "Increasing"),
            ("stable", "Stable"),
            ("decreasing", "Decreasing"),
        ],
        compute="_compute_stats",
        store=True,
    )

    @api.depends("alert_history_ids", "balance_history_ids")
    def _compute_stats(self):
        for record in self:
            record.total_alerts = len(record.alert_history_ids)
            yesterday = datetime.now() - timedelta(hours=24)
            recent_balances = record.balance_history_ids.filtered(
                lambda h, cutoff=yesterday: h.check_date >= cutoff
            )
            if recent_balances:
                record.avg_balance_24h = sum(recent_balances.mapped("balance")) / len(
                    recent_balances
                )
            else:
                record.avg_balance_24h = record.current_balance
            if len(recent_balances) >= 2:
                sorted_balances = recent_balances.sorted("check_date")
                first_balance = sorted_balances[0].balance
                last_balance = sorted_balances[-1].balance
                change_percent = (
                    (last_balance - first_balance) / first_balance * 100
                    if first_balance > 0
                    else 0
                )
                if change_percent > 5:
                    record.balance_trend = "increasing"
                elif change_percent < -5:
                    record.balance_trend = "decreasing"
                else:
                    record.balance_trend = "stable"
            else:
                record.balance_trend = "stable"

    @api.constrains("low_threshold", "high_threshold", "critical_threshold")
    def _check_thresholds(self):
        for record in self:
            if record.low_threshold and record.high_threshold:
                if record.low_threshold >= record.high_threshold:
                    raise ValidationError(
                        self.env._("Low threshold must be less than high threshold")
                    ) from None
            if record.critical_threshold and record.low_threshold:
                if record.critical_threshold >= record.low_threshold:
                    raise ValidationError(
                        self.env._("Critical threshold must be less than low threshold")
                    ) from None

    def action_check_balance_now(self):
        """Manually trigger balance check"""
        self.ensure_one()
        self._check_wallet_balance()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": "Balance Check Complete",
                "message": f"Current balance: {self.current_balance:.8f} BTC",
                "type": "success",
            },
        }

    def _check_wallet_balance(self):
        """Check the balance of the associated multisig wallet"""
        self.ensure_one()
        if not self.active:
            return
        try:
            wallet = self.multisig_wallet_id
            if not wallet.is_complete:
                _logger.warning(
                    f"Cannot check balance for incomplete wallet {wallet.name}"
                )
                return
            total_balance = 0.0
            addresses_to_check = self._get_wallet_addresses()
            for address in addresses_to_check:
                try:
                    fetcher = self.env["crypto.bitcoin.transaction.fetcher"]
                    balance_info = fetcher.get_address_balance(
                        address, wallet.network or "mainnet"
                    )
                    total_balance += balance_info.get("balance", 0.0)
                except Exception as e:
                    _logger.warning(
                        f"Failed to get balance for address {address}: {e!s}"
                    )
                    continue
            self.previous_balance = self.current_balance
            self.current_balance = total_balance
            self.last_check_date = fields.Datetime.now()
            self._create_balance_history(total_balance)
            self._check_alert_conditions()
        except Exception as e:
            _logger.error(f"Failed to check balance for monitor {self.name}: {e!s}")
            self._create_alert("error", f"Balance check failed: {e!s}")

    def _get_wallet_addresses(self):
        """Get all addresses for the multisig wallet"""
        self.ensure_one()
        addresses = []
        try:
            wallet = self.multisig_wallet_id
            for change in [0, 1]:
                for index in range(20):
                    try:
                        addr_info = wallet._generate_multisig_addresses(
                            change=change, count=1
                        )
                        if addr_info:
                            bip32_utils = self.env["crypto.bip32.utils"]
                            sorted_keys = wallet.cosigner_public_key_ids.sorted(
                                "cosigner_index"
                            )
                            xpubs_with_paths = []
                            for key in sorted_keys:
                                if key.xpub:
                                    xpubs_with_paths.append(
                                        (
                                            key.xpub,
                                            key.derivation_path or "m/48'/0'/0'/2'",
                                        )
                                    )
                            addr_info = bip32_utils.generate_multisig_address(
                                xpubs_with_paths=xpubs_with_paths,
                                m_threshold=wallet.m_of_n_threshold,
                                script_type=wallet.script_type,
                                change=change,
                                index=index,
                            )
                            addresses.append(addr_info["address"])
                    except Exception as e:
                        _logger.debug(
                            f"Could not generate address {change}/{index}: {e!s}"
                        )
                        break
        except Exception as e:
            _logger.error(f"Failed to get wallet addresses: {e!s}")
        return addresses

    def _create_balance_history(self, balance):
        """Create a balance history record"""
        self.env["crypto.bitcoin.balance.history"].create(
            {
                "monitor_id": self.id,
                "balance": balance,
                "check_date": fields.Datetime.now(),
            }
        )

    def _check_alert_conditions(self):
        """Check if any alert conditions are met"""
        self.ensure_one()
        if not self.active:
            return
        if self.alerts_sent_today >= self.max_alerts_per_day:
            return
        if self.last_alert_date:
            time_since_last = datetime.now() - self.last_alert_date
            if time_since_last.total_seconds() < self.alert_frequency_hours * 3600:
                return
        alerts_to_send = []
        if self.monitor_type == "threshold":
            alerts_to_send.extend(self._check_threshold_alerts())
        elif self.monitor_type == "change":
            alerts_to_send.extend(self._check_change_alerts())
        elif self.monitor_type == "velocity":
            alerts_to_send.extend(self._check_velocity_alerts())
        for alert_type, message in alerts_to_send:
            self._create_alert(alert_type, message)

    def _check_threshold_alerts(self):
        """Check balance threshold conditions"""
        alerts = []
        balance = self.current_balance
        if self.critical_threshold and balance <= self.critical_threshold:
            alerts.append(
                (
                    "critical",
                    f"CRITICAL: Balance {balance:.8f} BTC is at or below critical threshold {self.critical_threshold:.8f} BTC",
                )
            )
        elif self.low_threshold and balance <= self.low_threshold:
            alerts.append(
                (
                    "low",
                    f"LOW BALANCE: Balance {balance:.8f} BTC is at or below threshold {self.low_threshold:.8f} BTC",
                )
            )
        elif self.high_threshold and balance >= self.high_threshold:
            alerts.append(
                (
                    "high",
                    f"HIGH BALANCE: Balance {balance:.8f} BTC is at or above threshold {self.high_threshold:.8f} BTC",
                )
            )
        return alerts

    def _check_change_alerts(self):
        """Check balance change conditions"""
        alerts = []
        if self.previous_balance == 0:
            return alerts
        balance_change = self.current_balance - self.previous_balance
        change_percent = (
            balance_change / self.previous_balance * 100
            if self.previous_balance > 0
            else 0
        )
        if (
            self.change_threshold_percent
            and abs(change_percent) >= self.change_threshold_percent
        ):
            direction = "increased" if balance_change > 0 else "decreased"
            alerts.append(
                (
                    "change",
                    f"BALANCE CHANGE: Balance {direction} by {abs(change_percent):.2f}% ({balance_change:+.8f} BTC)",
                )
            )
        if (
            self.change_threshold_absolute
            and abs(balance_change) >= self.change_threshold_absolute
        ):
            direction = "increased" if balance_change > 0 else "decreased"
            alerts.append(
                (
                    "change",
                    f"BALANCE CHANGE: Balance {direction} by {abs(balance_change):.8f} BTC",
                )
            )
        return alerts

    def _check_velocity_alerts(self):
        """Check spending velocity conditions"""
        alerts = []
        if not self.velocity_limit_btc or not self.velocity_period_hours:
            return alerts
        cutoff_time = datetime.now() - timedelta(hours=self.velocity_period_hours)
        wallet = self.multisig_wallet_id
        recent_txs = wallet.multisig_transaction_ids.filtered(
            lambda tx: tx.date >= cutoff_time and tx.amount < 0
        )
        total_spent = sum(abs(tx.amount) for tx in recent_txs)
        if total_spent >= self.velocity_limit_btc:
            alerts.append(
                (
                    "velocity",
                    f"VELOCITY LIMIT: {total_spent:.8f} BTC spent in last {self.velocity_period_hours}h (limit: {self.velocity_limit_btc:.8f} BTC)",
                )
            )
        return alerts

    def _create_alert(self, alert_type, message):
        """Create and send an alert"""
        self.ensure_one()
        alert = self.env["crypto.bitcoin.balance.alert"].create(
            {
                "monitor_id": self.id,
                "alert_type": alert_type,
                "message": message,
                "alert_date": fields.Datetime.now(),
            }
        )
        self.last_alert_date = fields.Datetime.now()
        self.alerts_sent_today += 1
        self._send_alert_notifications(alert)
        self.message_post(
            body=self.env._(
                "🚨 %(arg0)s ALERT: %(arg1)s", arg0=alert_type.upper(), arg1=message
            ),
            subject=self.env._("Balance Alert - %s", self.name),
        )

    def _send_alert_notifications(self, alert):
        """Send email notifications for alert"""
        self.ensure_one()
        if not (self.notify_users_ids or self.notify_emails):
            return
        template = self.email_template_id
        if not template:
            template = self.env.ref(
                "account_cryptocurrency_bitcoin.email_template_balance_alert",
                raise_if_not_found=False,
            )
        if template:
            for user in self.notify_users_ids:
                if user.email:
                    template.with_context(alert_id=alert.id).send_mail(
                        self.id,
                        force_send=True,
                        email_values={
                            "email_to": user.email,
                            "recipient_ids": [(4, user.partner_id.id)],
                        },
                    )
            if self.notify_emails:
                emails = [
                    email.strip()
                    for email in self.notify_emails.split(",")
                    if email.strip()
                ]
                for email in emails:
                    template.with_context(alert_id=alert.id).send_mail(
                        self.id, force_send=True, email_values={"email_to": email}
                    )

    @api.model
    def _cron_check_all_balances(self):
        """Cron job to check all active monitors"""
        monitors = self.search([("active", "=", True)])
        for monitor in monitors:
            try:
                monitor._check_wallet_balance()
            except Exception as e:
                _logger.error(
                    f"Failed to check balance for monitor {monitor.name}: {e!s}"
                )
        now = datetime.now()
        if now.hour == 0:
            monitors.write({"alerts_sent_today": 0})

    @api.model
    def _cron_send_daily_summaries(self):
        """Cron job to send daily balance summaries"""
        monitors = self.search(
            [("active", "=", True), ("notify_users_ids", "!=", False)]
        )
        summary_template = self.env.ref(
            "account_cryptocurrency_bitcoin.email_template_balance_summary",
            raise_if_not_found=False,
        )
        if not summary_template:
            _logger.warning("Daily balance summary template not found")
            return
        for monitor in monitors:
            try:
                for user in monitor.notify_users_ids:
                    if user.email:
                        summary_template.send_mail(
                            monitor.id,
                            force_send=True,
                            email_values={
                                "email_to": user.email,
                                "recipient_ids": [(4, user.partner_id.id)],
                            },
                        )
                _logger.info(f"Daily summary sent for monitor {monitor.name}")
            except Exception as e:
                _logger.error(
                    f"Failed to send daily summary for monitor {monitor.name}: {e!s}"
                )


class CryptoBitcoinBalanceHistory(models.Model):
    _name = "crypto.bitcoin.balance.history"
    _description = "Bitcoin Balance History"
    _order = "check_date desc"
    monitor_id = fields.Many2one(
        "crypto.bitcoin.balance.monitor",
        string="Monitor",
        required=True,
        ondelete="cascade",
    )
    balance = fields.Float(string="Balance (BTC)", digits=(16, 8), required=True)
    check_date = fields.Datetime(required=True)
    notes = fields.Text()


class CryptoBitcoinBalanceAlert(models.Model):
    _name = "crypto.bitcoin.balance.alert"
    _description = "Bitcoin Balance Alert"
    _order = "alert_date desc"
    monitor_id = fields.Many2one(
        "crypto.bitcoin.balance.monitor",
        string="Monitor",
        required=True,
        ondelete="cascade",
    )
    alert_type = fields.Selection(
        [
            ("low", "Low Balance"),
            ("high", "High Balance"),
            ("critical", "Critical Balance"),
            ("change", "Balance Change"),
            ("velocity", "Velocity Limit"),
            ("error", "Error"),
        ],
        required=True,
    )
    message = fields.Text(string="Alert Message", required=True)
    alert_date = fields.Datetime(required=True)
    acknowledged = fields.Boolean(default=False)
    acknowledged_by = fields.Many2one("res.users")
    acknowledged_date = fields.Datetime()

    def action_acknowledge(self):
        """Acknowledge the alert"""
        self.ensure_one()
        self.write(
            {
                "acknowledged": True,
                "acknowledged_by": self.env.user.id,
                "acknowledged_date": fields.Datetime.now(),
            }
        )
