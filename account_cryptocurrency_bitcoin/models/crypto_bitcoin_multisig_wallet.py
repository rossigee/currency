import base64
import logging

from odoo import api, fields, models
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


class CryptoBitcoinMultisigWallet(models.Model):
    _name = "crypto.bitcoin.multisig.wallet"
    _description = "Crypto Bitcoin Multisig Wallet"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    name = fields.Char(required=True, tracking=True)
    description = fields.Text(tracking=True)
    notes = fields.Text()
    m_of_n_threshold = fields.Integer(
        string="Required Signatures (M)",
        required=True,
        default=2,
        help="Number of signatures required to spend (M in M-of-N)",
        tracking=True,
    )
    total_cosigners = fields.Integer(
        string="Total Cosigners (N)",
        required=True,
        default=3,
        help="Total number of cosigners (N in M-of-N)",
        tracking=True,
    )
    script_type = fields.Selection(
        [
            ("p2sh", "P2SH (Legacy Multisig)"),
            ("p2wsh", "P2WSH (Native SegWit)"),
            ("p2sh_p2wsh", "P2SH-P2WSH (Wrapped SegWit)"),
        ],
        required=True,
        default="p2wsh",
        help="Multisig script type for address generation",
        tracking=True,
    )
    sorted_keys = fields.Boolean(
        default=True,
        help="Whether to use sorted multisig (BIP67) for deterministic key ordering",
    )
    network = fields.Selection(
        [("mainnet", "Bitcoin Mainnet"), ("testnet", "Bitcoin Testnet")],
        required=True,
        default="mainnet",
    )
    cosigner_public_key_ids = fields.One2many(
        "crypto.bitcoin.public.key",
        "multisig_wallet_id",
        string="Cosigner Public Keys",
        domain=[("key_type", "=", "multisig")],
    )
    wallet_ids = fields.Many2many("crypto.bitcoin.wallet", string="Associated Wallets")
    signer_count = fields.Integer(
        string="Signer count", compute="_compute_signer_count", store=True
    )
    multisig_transaction_ids = fields.One2many(
        "crypto.bitcoin.transaction",
        "multisig_wallet_id",
        string="Multisig Transactions",
    )
    balance_monitor_ids = fields.One2many(
        "crypto.bitcoin.balance.monitor",
        "multisig_wallet_id",
        string="Balance Monitors",
    )
    is_complete = fields.Boolean(
        string="Configuration Complete", compute="_compute_completeness", store=False
    )
    vault_status_summary = fields.Text(
        compute="_compute_vault_status_summary", store=False
    )
    has_vault_issues = fields.Boolean(
        compute="_compute_vault_status_summary", store=False
    )
    bsms_content = fields.Text(
        string="BSMS File Content", compute="_compute_bsms_content", store=False
    )
    max_address_count = fields.Integer(
        default=20, help="Maximum number of addresses to generate at once"
    )
    derived_receive_addresses = fields.Text(
        string="Receive Addresses",
        compute="_compute_derived_addresses",
        store=False,
        help="Multisig receive addresses (m/0/x)",
    )
    derived_change_addresses = fields.Text(
        string="Change Addresses",
        compute="_compute_derived_addresses",
        store=False,
        help="Multisig change addresses (m/1/x)",
    )

    @api.depends("total_cosigners", "cosigner_public_key_ids")
    def _compute_signer_count(self):
        """Maintain backward compatibility"""
        for record in self:
            record.signer_count = len(record.cosigner_public_key_ids)

    @api.depends(
        "m_of_n_threshold",
        "total_cosigners",
        "cosigner_public_key_ids",
        "script_type",
        "has_vault_issues",
    )
    def _compute_completeness(self):
        """Check if multisig wallet configuration is complete"""
        for record in self:
            cond1 = record.m_of_n_threshold > 0
            cond2 = record.total_cosigners > 0
            cond3 = record.m_of_n_threshold <= record.total_cosigners
            cond4 = len(record.cosigner_public_key_ids) == record.total_cosigners
            cond5 = bool(record.script_type)
            cond6 = all(key.xpub for key in record.cosigner_public_key_ids)
            cond7 = not record.has_vault_issues
            _logger.info(f"Multisig {record.name} completeness check:")
            _logger.info(
                f"  m_of_n_threshold > 0: {cond1} (value: {record.m_of_n_threshold})"
            )
            _logger.info(
                f"  total_cosigners > 0: {cond2} (value: {record.total_cosigners})"
            )
            _logger.info(f"  m <= n: {cond3}")
            _logger.info(
                f"  cosigner count matches: {cond4} ({len(record.cosigner_public_key_ids)} == {record.total_cosigners})"
            )
            _logger.info(f"  script_type set: {cond5} (value: {record.script_type})")
            _logger.info(f"  all have xpub: {cond6}")
            _logger.info(
                f"  no vault issues: {cond7} (has_vault_issues: {record.has_vault_issues})"
            )
            for i, key in enumerate(record.cosigner_public_key_ids):
                _logger.info(
                    f"    Key {i + 1} ({key.name}): xpub={('✓' if key.xpub else '✗')}, vault_status='{key.vault_status}'"
                )
            record.is_complete = (
                cond1 and cond2 and cond3 and cond4 and cond5 and cond6 and cond7
            )
            _logger.info(f"  Final result: {record.is_complete}")

    @api.depends("cosigner_public_key_ids.vault_status", "cosigner_public_key_ids.xpub")
    def _compute_vault_status_summary(self):
        """Compute vault status summary for all cosigners"""
        for record in self:
            if not record.cosigner_public_key_ids:
                record.vault_status_summary = ""
                record.has_vault_issues = False
                continue
            status_items = []
            has_issues = False
            for key in record.cosigner_public_key_ids:
                vault_status = key.vault_status or ""
                if not key.xpub:
                    status_items.append(f"❌ {key.name}: No XPUB available")
                    has_issues = True
                elif "❌" in vault_status:
                    status_items.append(f"❌ {key.name}: {vault_status}")
                    if not key.xpub:
                        has_issues = True
                elif "⚠️" in vault_status:
                    status_items.append(f"⚠️ {key.name}: {vault_status}")
                    if not key.xpub:
                        has_issues = True
                elif "✅" in vault_status:
                    status_items.append(f"✅ {key.name}: Connected")
                elif "⚪" in vault_status:
                    status_items.append(f"⚪ {key.name}: {vault_status}")
                    if not key.xpub:
                        has_issues = True
                else:
                    status_items.append(f"⚪ {key.name}: Unknown status")
                    if not key.xpub:
                        has_issues = True
            record.vault_status_summary = "\n".join(status_items)
            record.has_vault_issues = has_issues

    @api.depends(
        "cosigner_public_key_ids", "m_of_n_threshold", "script_type", "network"
    )
    def _compute_bsms_content(self):
        """Generate BSMS (Bitcoin Secure Multisig Standard) file content per BIP-129 Descriptor Record format"""
        for record in self:
            if not record.is_complete:
                record.bsms_content = ""
                continue
            try:
                bsms_lines = []
                bsms_lines.append("BSMS 1.0")
                script_type_map = {"p2sh": "sh", "p2wsh": "wsh", "p2sh_p2wsh": "sh"}
                outer_script = script_type_map.get(record.script_type, "wsh")
                sorted_keys = record.cosigner_public_key_ids.sorted("cosigner_index")
                key_entries = []
                for key in sorted_keys:
                    if key.xpub:
                        master_fp = key.master_fingerprint or "00000000"
                        derivation = key.derivation_path or "48'/0'/0'/2'"
                        derivation = derivation.removeprefix("m/")
                        key_entry = f"[{master_fp}/{derivation}]{key.xpub}"
                        key_entries.append(key_entry)
                if len(key_entries) == record.total_cosigners:
                    if record.script_type == "p2sh_p2wsh":
                        inner_desc = f"wsh(sortedmulti({record.m_of_n_threshold},{','.join(key_entries)}))"
                        descriptor = f"sh({inner_desc})"
                    else:
                        descriptor = f"{outer_script}(sortedmulti({record.m_of_n_threshold},{','.join(key_entries)}))"
                    bsms_lines.append(descriptor)
                    bsms_lines.append("/0/*,/1/*")
                    try:
                        first_address = record._generate_first_multisig_address()
                        bsms_lines.append(first_address)
                    except Exception as addr_error:
                        _logger.warning(
                            f"Failed to generate first address: {addr_error!s}"
                        )
                        bsms_lines.append("# Error generating first address")
                else:
                    bsms_lines.append("# Error: Not all cosigner XPUBs are available")
                    bsms_lines.append("/0/*,/1/*")
                    bsms_lines.append("# Cannot generate first address")
                record.bsms_content = "\n".join(bsms_lines)
            except Exception as e:
                _logger.warning(f"Failed to generate BSMS for {record.name}: {e!s}")
                record.bsms_content = f"# Error generating BSMS: {e!s}\n/0/*,/1/*\n# Cannot generate address"

    def _generate_first_multisig_address(self):
        """Generate the first multisig address (m/0/0) using utility class"""
        self.ensure_one()
        if not self.is_complete:
            raise ValidationError(
                self.env._("Cannot generate address: multisig wallet not complete")
            ) from None
        sorted_keys = self.cosigner_public_key_ids.sorted("cosigner_index")
        xpubs_with_paths = []
        for key in sorted_keys:
            if not key.xpub:
                raise ValidationError(
                    self.env._("Missing XPUB for cosigner %s", key.name)
                ) from None
            xpubs_with_paths.append((key.xpub, key.derivation_path or "m/48'/0'/0'/2'"))
        bip32_utils = self.env["crypto.bip32.utils"]
        addr_info = bip32_utils.generate_multisig_address(
            xpubs_with_paths=xpubs_with_paths,
            m_threshold=self.m_of_n_threshold,
            script_type=self.script_type,
            change=0,
            index=0,
        )
        return addr_info["address"]

    @api.depends(
        "cosigner_public_key_ids",
        "m_of_n_threshold",
        "script_type",
        "is_complete",
        "max_address_count",
    )
    def _compute_derived_addresses(self):
        """Compute derived multisig addresses for display"""
        for record in self:
            if not record.is_complete:
                record.derived_receive_addresses = (
                    "Multisig wallet configuration incomplete"
                )
                record.derived_change_addresses = (
                    "Multisig wallet configuration incomplete"
                )
                continue
            try:
                missing_xpubs = []
                for key in record.cosigner_public_key_ids:
                    if not key.xpub:
                        missing_xpubs.append(key.name)
                if missing_xpubs:
                    error_msg = f"Missing XPUBs for cosigners: {', '.join(missing_xpubs)}\n\nPossible causes:\n• Vault server not accessible\n• XPUBs not imported for these cosigners\n• Vault authentication issues\n\nTo resolve:\n1. Check vault connectivity\n2. Verify cosigner public keys have XPUBs imported\n3. Check vault environment variables (VAULT_ADDR, VAULT_TOKEN)"
                    record.derived_receive_addresses = error_msg
                    record.derived_change_addresses = error_msg
                    continue
                receive_addrs = record._generate_multisig_addresses(
                    change=0, count=record.max_address_count
                )
                receive_text = "\n".join(
                    [
                        f"m/0/{addr['index']}: {addr['address']}"
                        for addr in receive_addrs
                    ]
                )
                record.derived_receive_addresses = receive_text
                change_addrs = record._generate_multisig_addresses(
                    change=1, count=record.max_address_count
                )
                change_text = "\n".join(
                    [f"m/1/{addr['index']}: {addr['address']}" for addr in change_addrs]
                )
                record.derived_change_addresses = change_text
            except ValidationError as ve:
                _logger.warning(
                    f"Validation error computing derived addresses for {record.name}: {ve!s}"
                )
                error_msg = f"Validation error: {ve!s}"
                record.derived_receive_addresses = error_msg
                record.derived_change_addresses = error_msg
            except Exception as e:
                _logger.warning(
                    f"Failed to compute derived addresses for {record.name}: {e!s}"
                )
                error_msg = f"Error generating addresses: {e!s}"
                record.derived_receive_addresses = error_msg
                record.derived_change_addresses = error_msg

    def _generate_multisig_addresses(self, change=0, count=20):
        """Generate multiple multisig addresses using utility class"""
        self.ensure_one()
        if not self.is_complete:
            raise ValidationError(
                self.env._("Cannot generate addresses: multisig wallet not complete")
            ) from None
        sorted_keys = self.cosigner_public_key_ids.sorted("cosigner_index")
        xpubs_with_paths = []
        for key in sorted_keys:
            if not key.xpub:
                raise ValidationError(
                    self.env._("Missing XPUB for cosigner %s", key.name)
                ) from None
            xpubs_with_paths.append((key.xpub, key.derivation_path or "m/48'/0'/0'/2'"))
        addresses = []
        bip32_utils = self.env["crypto.bip32.utils"]
        for index in range(count):
            try:
                addr_info = bip32_utils.generate_multisig_address(
                    xpubs_with_paths=xpubs_with_paths,
                    m_threshold=self.m_of_n_threshold,
                    script_type=self.script_type,
                    change=change,
                    index=index,
                )
                addresses.append(addr_info)
            except Exception as e:
                _logger.error(f"Failed to generate address at {change}/{index}: {e!s}")
                continue
        return addresses

    @api.constrains("m_of_n_threshold", "total_cosigners")
    def _check_threshold_validity(self):
        """Validate M-of-N threshold"""
        for record in self:
            if record.m_of_n_threshold <= 0:
                raise ValidationError(
                    self.env._("Required signatures (M) must be greater than 0")
                )
            if record.total_cosigners <= 0:
                raise ValidationError(
                    self.env._("Total cosigners (N) must be greater than 0")
                )
            if record.m_of_n_threshold > record.total_cosigners:
                raise ValidationError(
                    self.env._(
                        "Required signatures (M) cannot exceed total cosigners (N)"
                    )
                )

    def action_download_bsms(self):
        """Generate and download BSMS file"""
        self.ensure_one()
        if not self.is_complete:
            raise ValidationError(
                self.env._(
                    "Cannot generate BSMS file: Multisig wallet configuration is incomplete. Ensure all cosigner public keys are added and have valid XPUBs."
                )
            )
        filename = f"{self.name.replace(' ', '_')}_multisig.bsms"
        attachment = self.env["ir.attachment"].create(
            {
                "name": filename,
                "type": "binary",
                "datas": base64.b64encode(self.bsms_content.encode("utf-8")),
                "res_model": self._name,
                "res_id": self.id,
                "mimetype": "text/plain",
            }
        )
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{attachment.id}?download=true",
            "target": "self",
        }

    def action_add_cosigner(self):
        """Launch wizard to add a cosigner public key"""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "Add Cosigner Public Key",
            "res_model": "wizard.import.xpub",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_key_type": "multisig",
                "default_script_type": self.script_type,
                "default_multisig_wallet_id": self.id,
                "default_account_index": 0,
                "default_cosigner_index": len(self.cosigner_public_key_ids),
                "default_name": f"{self.name} - Cosigner {len(self.cosigner_public_key_ids) + 1}",
            },
        }

    def create_multisig_wallet(self):
        """Legacy method for backward compatibility"""
        return {"type": "ir.actions.act_window_close"}

    def action_import_transactions(self):
        """Import transactions for all addresses derived from this multisig wallet"""
        self.ensure_one()
        if not self.is_complete:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": "Wallet Incomplete",
                    "message": "Multisig wallet configuration is incomplete. Cannot derive addresses for transaction import.",
                    "type": "warning",
                },
            }
        job = self.with_delay(
            description=f"Import transactions for {self.name}"
        )._import_transactions_background()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": "Transaction Import Started",
                "message": f"Transaction import has been queued as background job (#{job.uuid[:8]}). Check Bitcoin Job Queue for progress.",
                "type": "info",
            },
        }

    def _import_transactions_background(self):
        """Import transactions in background job"""
        try:
            check_count = min(self.max_address_count, 50)
            chunk_size = 5
            total_created = 0
            total_updated = 0
            total_transactions = 0
            addresses_with_transactions = 0
            addresses_processed = 0
            total_addresses = check_count * 2
            for change in [0, 1]:
                for index in range(check_count):
                    try:
                        addr_info = self._generate_multisig_addresses(
                            change=change, count=1
                        )
                        if not addr_info:
                            continue
                        sorted_keys = self.cosigner_public_key_ids.sorted(
                            "cosigner_index"
                        )
                        xpubs_with_paths = []
                        for key in sorted_keys:
                            if not key.xpub:
                                raise ValidationError(
                                    self.env._("Missing XPUB for cosigner %s", key.name)
                                ) from None
                            xpubs_with_paths.append(
                                (key.xpub, key.derivation_path or "m/48'/0'/0'/2'")
                            )
                        bip32_utils = self.env["crypto.bip32.utils"]
                        addr_info = bip32_utils.generate_multisig_address(
                            xpubs_with_paths=xpubs_with_paths,
                            m_threshold=self.m_of_n_threshold,
                            script_type=self.script_type,
                            change=change,
                            index=index,
                        )
                        address = addr_info["address"]
                        result = (
                            self.env["crypto.bitcoin.transaction"]
                            .with_context(multisig_wallet=self)
                            .fetch_address_transactions(address, network="mainnet")
                        )
                        total_created += result["created"]
                        total_updated += result["updated"]
                        total_transactions += result["total"]
                        if result["total"] > 0:
                            addresses_with_transactions += 1
                        addresses_processed += 1
                    except Exception as addr_error:
                        addresses_processed += 1
                        _logger.warning(
                            f"Failed to process address at {change}/{index}: {addr_error!s}"
                        )
                        continue
            message = f"Multisig transaction import complete!\n• {total_created} new transactions\n• {total_updated} updated transactions\n• {total_transactions} total found\n• {addresses_with_transactions} addresses with transactions\n• {check_count * 2} addresses scanned (receive + change)"
            self.env.user.notify_success(
                message=message, title="✅ Transaction Import Complete", sticky=True
            )
            self.activity_schedule(
                "mail.mail_activity_data_todo",
                summary="Transaction Import Completed",
                note=message,
                user_id=self.env.user.id,
            )
            _logger.info(
                f"Background transaction import completed for multisig wallet {self.name}: {total_created} new, {total_updated} updated"
            )
        except Exception as e:
            error_msg = f"Failed to import multisig transactions: {e!s}"
            _logger.error(
                f"Background transaction import failed for multisig wallet {self.name}: {e!s}"
            )
            self.env.user.notify_danger(
                message=error_msg, title="Transaction Import Failed"
            )
            raise
