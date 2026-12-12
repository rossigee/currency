import hashlib
import logging
import uuid

import base58

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .crypto_config import get_gap_limit, get_max_derivation_count

_logger = logging.getLogger(__name__)


class CryptoInvestmentXpub(models.Model):
    _name = "crypto.investment.xpub"
    _description = "Crypto Investment XPUB"
    _token_uuid_unique = models.Constraint(
        "UNIQUE(token_uuid)",
        "Token UUID must be unique",
    )
    name = fields.Char(required=True)
    token_uuid = fields.Char(
        string="Token UUID",
        required=True,
        default=lambda self: str(uuid.uuid4()),
        copy=False,
        index=True,
    )
    asset_type = fields.Selection(
        [("btc", "Bitcoin"), ("eth", "Ethereum"), ("other", "Other BIP44 Asset")],
        required=True,
        default="btc",
        help="Cryptocurrency asset type this XPUB is for",
    )
    holding_id = fields.Many2one(
        "crypto.investment.holding",
        string="Holding",
        help="Associated crypto holding for this XPUB",
    )
    owner_id = fields.Many2one("res.partner", string="Owner")
    notes = fields.Text()
    key_type = fields.Selection(
        [
            ("master", "Master Key (m/)"),
            ("account", "Account Key (m/purpose'/coin'/account')"),
            ("multisig", "Cosigner Key (m/48'/coin'/account'/script_type')"),
        ],
        required=True,
        default="master",
        help="Master keys derive from root, Account keys for BIP44, Cosigner keys for BIP48/multisig wallets",
    )
    derivation_path = fields.Char(
        readonly=True,
        help="BIP44/BIP49/BIP84 derivation path (e.g., m/84'/0'/0' for BTC native SegWit)",
    )
    account_index = fields.Integer(help="BIP44 account index for account/multisig keys")
    fingerprint = fields.Char(
        string="Key Fingerprint", compute="_compute_xpub_details", store=False
    )
    master_fingerprint = fields.Char(
        help="Root key fingerprint for wallet identification (8 hex chars)"
    )
    script_type = fields.Selection(
        [
            ("p2sh", "P2SH (Legacy)"),
            ("p2wsh", "P2WSH (Native SegWit)"),
            ("p2sh_p2wsh", "P2SH-P2WSH (Wrapped SegWit)"),
        ],
        help="Multisig script type for BIP48 derivation",
    )
    cosigner_index = fields.Integer(
        help="Index of this cosigner in the multisig setup (0-based)"
    )
    partner_id = fields.Many2one(
        "res.partner",
        string="Assigned Partner",
        help="Partner this account key is assigned to for payment processing",
    )
    xpub = fields.Char(string="XPUB", help="Extended Public Key for address derivation")
    vault_status = fields.Char(
        default="not_configured", help="Status of vault connectivity for this key"
    )
    xpub_hash = fields.Char(
        string="XPUB Hash",
        compute="_compute_xpub_hash",
        store=True,
        index=True,
        help="SHA256 hash of XPUB+derivation_path for efficient lookups",
    )
    xpub_version = fields.Char(
        string="XPUB Version", compute="_compute_xpub_details", store=False
    )
    xpub_depth = fields.Integer(
        string="Depth", compute="_compute_xpub_details", store=False
    )
    xpub_parent_fingerprint = fields.Char(
        string="Parent Fingerprint", compute="_compute_xpub_details", store=False
    )
    xpub_child_number = fields.Integer(
        string="Child Number", compute="_compute_xpub_details", store=False
    )
    xpub_chain_code = fields.Char(
        string="Chain Code", compute="_compute_xpub_details", store=False
    )
    xpub_public_key = fields.Char(
        string="Public Key", compute="_compute_xpub_details", store=False
    )
    max_derivation_count = fields.Integer(
        default=lambda self: get_max_derivation_count(self.env),
        help="Maximum number of addresses that can be derived at once",
    )
    gap_limit = fields.Integer(
        default=lambda self: get_gap_limit(self.env),
        help="Stop scanning after this many unused addresses",
    )
    last_scanned_receive_index = fields.Integer(
        default=-1, help="Last receive address index that was scanned"
    )
    last_scanned_change_index = fields.Integer(
        default=-1, help="Last change address index that was scanned"
    )
    derived_receive_addresses = fields.Text(
        string="Receive Addresses",
        compute="_compute_derived_addresses",
        store=False,
        help="First 20 receive addresses derived from this XPUB",
    )
    derived_change_addresses = fields.Text(
        string="Change Addresses",
        compute="_compute_derived_addresses",
        store=False,
        help="First 20 change addresses derived from this XPUB",
    )
    address_cache = fields.Text(
        help="JSON cache of derived addresses to avoid repeated computation"
    )

    @api.depends("xpub")
    def _compute_xpub_details(self):
        """Compute parsed XPUB details for display"""
        for record in self:
            if not record.xpub:
                record.xpub_version = ""
                record.xpub_depth = 0
                record.xpub_parent_fingerprint = ""
                record.xpub_child_number = 0
                record.xpub_chain_code = ""
                record.xpub_public_key = ""
                record.fingerprint = ""
                continue
            try:
                decoded = base58.b58decode_check(record.xpub)
                record.xpub_version = decoded[:4].hex()
                record.xpub_depth = decoded[4]
                record.xpub_parent_fingerprint = decoded[5:9].hex()
                record.xpub_child_number = int.from_bytes(decoded[9:13], "big")
                record.xpub_chain_code = decoded[13:45].hex()
                record.xpub_public_key = decoded[45:78].hex()
                public_key_bytes = decoded[45:78]
                try:
                    key_fingerprint = hashlib.new(
                        "ripemd160", hashlib.sha256(public_key_bytes).digest()
                    ).digest()[:4]
                    record.fingerprint = key_fingerprint.hex()
                except Exception as fp_error:
                    _logger.warning(
                        f"Failed to calculate fingerprint for {record.name}: {str(fp_error)}"
                    )
                    record.fingerprint = f"Error: {str(fp_error)}"
            except Exception as e:
                _logger.warning(
                    f"Failed to parse XPUB details for {record.name}: {str(e)}"
                )
                record.xpub_version = ""
                record.xpub_depth = 0
                record.xpub_parent_fingerprint = ""
                record.xpub_child_number = 0
                record.xpub_chain_code = ""
                record.xpub_public_key = ""
                record.fingerprint = f"Parse error: {str(e)}"

    @api.depends("xpub", "derivation_path")
    def _compute_xpub_hash(self):
        """Compute hash of XPUB + derivation path for lookups"""
        for record in self:
            if record.xpub and record.derivation_path:
                hash_input = f"{record.xpub}:{record.derivation_path}"
                record.xpub_hash = hashlib.sha256(hash_input.encode()).hexdigest()
            else:
                record.xpub_hash = ""

    @api.depends(
        "xpub",
        "max_derivation_count",
        "gap_limit",
        "key_type",
        "derivation_path",
        "asset_type",
    )
    def _compute_derived_addresses(self):
        """Compute preview of derived addresses for display"""
        for record in self:
            if not record.xpub:
                record.derived_receive_addresses = ""
                record.derived_change_addresses = ""
                continue
            try:
                address_type = self._get_address_type_from_path(
                    record.derivation_path or "m"
                )
                receive_count = min(record.max_derivation_count, record.gap_limit, 20)
                receive_addresses = self.env[
                    "crypto.investment.bip32.utils"
                ].derive_addresses_batch(
                    record.xpub,
                    start_index=0,
                    count=receive_count,
                    change=False,
                    address_type=address_type,
                )
                change_count = min(record.max_derivation_count, record.gap_limit, 20)
                change_addresses = self.env[
                    "crypto.investment.bip32.utils"
                ].derive_addresses_batch(
                    record.xpub,
                    start_index=0,
                    count=change_count,
                    change=True,
                    address_type=address_type,
                )
                record.derived_receive_addresses = self._format_address_list(
                    receive_addresses, "receive"
                )
                record.derived_change_addresses = self._format_address_list(
                    change_addresses, "change"
                )
            except Exception as e:
                _logger.error(
                    f"Failed to compute derived addresses for {record.name}: {str(e)}"
                )
                record.derived_receive_addresses = (
                    f"Error computing addresses: {str(e)}"
                )
                record.derived_change_addresses = f"Error computing addresses: {str(e)}"

    @api.constrains("xpub")
    def _validate_xpub(self):
        """Validate XPUB format"""
        for record in self:
            if record.xpub:
                try:
                    decoded = base58.b58decode_check(record.xpub)
                    if len(decoded) != 78:
                        raise ValidationError(
                            self.env._("Invalid XPUB length for %s", record.name)
                        )
                    version = decoded[:4]
                    if record.asset_type == "btc":
                        valid_versions = [
                            b"\x04\x88\xb2\x1e",
                            b"\x04\x9d|\xb2",
                            b"\x02\x95\xb4?",
                        ]
                        if version not in valid_versions:
                            raise ValidationError(
                                self.env._(
                                    "Invalid BTC XPUB version for %s", record.name
                                )
                            )
                except Exception as e:
                    raise ValidationError(
                        self.env._(
                            "Invalid XPUB format for %(arg0)s: %(arg1)s",
                            arg0=record.name,
                            arg1=str(e),
                        )
                    )

    def _get_address_type_from_path(self, derivation_path):
        """Determine the correct address type based on BIP derivation path"""
        if not derivation_path:
            return "bech32"
        if "44'" in derivation_path or "44h" in derivation_path:
            return "p2pkh"
        elif "49'" in derivation_path or "49h" in derivation_path:
            return "p2sh"
        elif "84'" in derivation_path or "84h" in derivation_path:
            return "bech32"
        elif "86'" in derivation_path or "86h" in derivation_path:
            return "taproot"
        else:
            return "bech32"

    def _format_address_list(self, addresses, address_type):
        """Format address list for display"""
        if not addresses:
            return f"No {address_type} addresses available"
        formatted = []
        for addr in addresses[:10]:
            short_addr = (
                addr.get("address", "unknown")[:20] + "..."
                if len(addr.get("address", "")) > 20
                else addr.get("address", "unknown")
            )
            formatted.append(f"{addr.get('index', 0)}: {short_addr}")
        result = (
            f"{address_type.capitalize()} addresses (showing first {len(formatted)}):\n"
            + "\n".join(formatted)
        )
        if len(addresses) > 10:
            result += f"\n... and {len(addresses) - 10} more"
        return result

    def get_derivation_info(self):
        """Get derivation path information for this key"""
        self.ensure_one()
        if self.key_type == "master":
            return {
                "base_path": "m/",
                "description": "Master key addresses",
                "standard": False,
            }
        elif self.key_type == "account":
            script_name = (
                "Native SegWit" if "84" in (self.derivation_path or "") else "Legacy"
            )
            return {
                "base_path": self.derivation_path,
                "description": f"BIP44 Account {self.account_index} ({script_name})",
                "standard": True,
                "receive_path": f"{self.derivation_path}/0/x",
                "change_path": f"{self.derivation_path}/1/x",
            }
        else:
            return {
                "base_path": self.derivation_path or "unknown",
                "description": "Unknown key type",
                "standard": False,
            }

    def scan_for_addresses(self, max_scan=100):
        """
        Scan for used addresses and update last scanned indices

        Args:
            max_scan (int): Maximum addresses to scan in one batch

        Returns:
            dict: Scan results with found addresses
        """
        self.ensure_one()
        if not self.xpub:
            return {"error": "No XPUB available"}
        try:
            results = {
                "receive_addresses": [],
                "change_addresses": [],
                "last_receive_index": self.last_scanned_receive_index,
                "last_change_index": self.last_scanned_change_index,
            }
            address_type = self._get_address_type_from_path(self.derivation_path or "m")
            start_receive = self.last_scanned_receive_index + 1
            receive_addresses = self.env[
                "crypto.investment.bip32.utils"
            ].derive_addresses_batch(
                self.xpub,
                start_index=start_receive,
                count=min(max_scan, self.max_derivation_count),
                change=False,
                address_type=address_type,
            )
            for addr_data in receive_addresses:
                address = addr_data.get("address")
                if address and self._check_address_has_activity(
                    address, self.asset_type
                ):
                    results["receive_addresses"].append(addr_data)
                    results["last_receive_index"] = max(
                        results["last_receive_index"], addr_data["index"]
                    )
            start_change = self.last_scanned_change_index + 1
            change_addresses = self.env[
                "crypto.investment.bip32.utils"
            ].derive_addresses_batch(
                self.xpub,
                start_index=start_change,
                count=min(max_scan // 2, self.max_derivation_count),
                change=True,
                address_type=address_type,
            )
            for addr_data in change_addresses:
                address = addr_data.get("address")
                if address and self._check_address_has_activity(
                    address, self.asset_type
                ):
                    results["change_addresses"].append(addr_data)
                    results["last_change_index"] = max(
                        results["last_change_index"], addr_data["index"]
                    )
            self.write(
                {
                    "last_scanned_receive_index": results["last_receive_index"],
                    "last_scanned_change_index": results["last_change_index"],
                }
            )
            return results
        except Exception as e:
            _logger.error(f"Address scanning failed for {self.name}: {str(e)}")
            return {"error": str(e)}

    def _check_address_has_activity(self, address, asset_type):
        """Check if address has any blockchain activity"""
        try:
            if asset_type == "btc":
                result = self.env["crypto.blockchain.api"].get_btc_balance(address)
                return result.get("success", False) and result.get("tx_count", 0) > 0
            elif asset_type == "eth":
                result = self.env["crypto.blockchain.api"].get_eth_balance(address)
                if result.get("success", False):
                    tx_result = self.env["crypto.blockchain.api"].get_eth_transactions(
                        address, limit=1
                    )
                    return (
                        tx_result.get("success", False)
                        and len(tx_result.get("transactions", [])) > 0
                    )
                return False
            else:
                return False
        except Exception as e:
            _logger.warning(f"Error checking address activity for {address}: {str(e)}")
            return False

    def get_all_known_addresses(self):
        """Get all addresses that have been scanned and found"""
        self.ensure_one()
        addresses = []
        if self.last_scanned_receive_index >= 0:
            address_type = self._get_address_type_from_path(self.derivation_path or "m")
            receive_addresses = self.env[
                "crypto.investment.bip32.utils"
            ].derive_addresses_batch(
                self.xpub,
                start_index=0,
                count=self.last_scanned_receive_index + 1,
                change=False,
                address_type=address_type,
            )
            addresses.extend(receive_addresses)
        if self.last_scanned_change_index >= 0:
            address_type = self._get_address_type_from_path(self.derivation_path or "m")
            change_addresses = self.env[
                "crypto.investment.bip32.utils"
            ].derive_addresses_batch(
                self.xpub,
                start_index=0,
                count=self.last_scanned_change_index + 1,
                change=True,
                address_type=address_type,
            )
            addresses.extend(change_addresses)
        return addresses

    def get_core_descriptors(self):
        """Build receive/change descriptors for Bitcoin Core (watch-only).

        Returns descriptor templates without private keys. Checksum should be
        added by Core getdescriptorinfo when importing/verifying.
        """
        self.ensure_one()
        if not self.xpub:
            raise ValidationError(self.env._("XPUB is required"))
        origin = ""
        if self.master_fingerprint and self.derivation_path:
            path = self.derivation_path.replace("m/", "")
            origin = f"[{self.master_fingerprint}/{path}]"
        key_expr = f"{origin}{self.xpub}/<0;1>/*"
        script = self._get_address_type_from_path(self.derivation_path or "m")
        if script == "p2pkh":
            desc = f"pkh({key_expr})"
        elif script == "p2sh-p2wpkh" or script == "p2sh":
            desc = f"sh(wpkh({key_expr}))"
        elif script == "p2wpkh" or script == "bech32":
            desc = f"wpkh({key_expr})"
        elif script == "p2tr" or script == "taproot":
            raise ValidationError(
                self.env._(
                    "Taproot/BIP86 descriptors are not supported; fail closed until Core-validated implementation is available"
                )
            )
        else:
            desc = f"wpkh({key_expr})"
        return {
            "descriptor": desc,
            "receive": desc.replace("<0;1>", "0"),
            "change": desc.replace("<0;1>", "1"),
            "script_type": script,
        }
