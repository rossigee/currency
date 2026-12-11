"""PSBT generation for watch-only Bitcoin Core wallets.

Creates unsigned PSBTs for external signing. This module never signs or
broadcasts transactions.
"""

import base64
import json
import logging
import os

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .crypto_config import get_gap_limit

_logger = logging.getLogger(__name__)


class CryptoInvestmentPsbt(models.Model):
    _name = "crypto.investment.psbt"
    _description = "Bitcoin PSBT"
    _order = "create_date desc, id desc"
    name = fields.Char(string="Reference", required=True, default="New", copy=False)
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("generated", "PSBT Generated"),
            ("signed", "Signed (External)"),
            ("cancelled", "Cancelled"),
        ],
        string="Status",
        default="draft",
        required=True,
        copy=False,
    )
    xpub_id = fields.Many2one(
        "crypto.investment.xpub",
        string="Source XPUB",
        required=True,
        domain="[('asset_type', '=', 'btc')]",
        help="Watch-only XPUB/descriptor source in the Bitcoin Core watch-only wallet.",
    )
    holding_id = fields.Many2one(
        "crypto.investment.holding",
        string="Holding",
        domain="[('asset_id.blockchain', 'ilike', 'bitcoin')]",
    )
    destination_address = fields.Char(required=True)
    amount = fields.Monetary(required=True, currency_field="currency_id")
    currency_id = fields.Many2one(
        "res.currency",
        string="Currency",
        required=True,
        default=lambda self: self.env.ref("base.THB", raise_if_not_found=False)
        or self.env.company.currency_id,
    )
    amount_btc = fields.Float(
        string="BTC Amount",
        digits=(16, 8),
        readonly=True,
        copy=False,
        help="BTC amount calculated at PSBT generation time.",
    )
    fee_rate_sat_vb = fields.Float(
        string="Fee Rate (sat/vB)",
        digits=(16, 3),
        help="Optional fee rate. Leave empty to let Bitcoin Core estimate/fund.",
    )
    subtract_fee_from_amount = fields.Boolean(
        help="If enabled, fee is deducted from the destination amount."
    )
    psbt_base64 = fields.Text(string="PSBT (base64)", readonly=True, copy=False)
    psbt_file = fields.Binary(
        string="PSBT File", readonly=True, copy=False, attachment=True
    )
    psbt_filename = fields.Char(string="PSBT Filename", readonly=True, copy=False)
    psbt_decoded = fields.Text(string="Decoded PSBT", readonly=True, copy=False)
    tx_fee_btc = fields.Float(
        string="Fee (BTC)", digits=(16, 8), readonly=True, copy=False
    )
    change_position = fields.Integer(
        string="Change Output Position", readonly=True, copy=False
    )
    generation_error = fields.Text(string="Last Error", readonly=True, copy=False)
    generated_at = fields.Datetime(readonly=True, copy=False)
    generated_by = fields.Many2one("res.users", readonly=True, copy=False)
    schedule_id = fields.Many2one(
        "crypto.investment.psbt.schedule", string="Schedule", readonly=True, copy=False
    )
    note = fields.Text(string="Notes")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "New") == "New":
                vals["name"] = (
                    self.env["ir.sequence"].next_by_code("crypto.investment.psbt")
                    or "New"
                )
        return super().create(vals_list)

    @api.constrains("amount")
    def _check_amount(self):
        for rec in self:
            if rec.amount <= 0:
                raise ValidationError(self.env._("Amount must be positive."))

    @api.onchange("xpub_id")
    def _onchange_xpub_id(self):
        for rec in self:
            if rec.xpub_id and rec.xpub_id.holding_id and (not rec.holding_id):
                rec.holding_id = rec.xpub_id.holding_id

    def _get_btc_currency(self):
        btc = self.env["res.currency"].search([("name", "=", "BTC")], limit=1)
        if not btc:
            raise UserError(self.env._("BTC currency is not configured."))
        return btc

    def _convert_to_btc(self):
        self.ensure_one()
        btc = self._get_btc_currency()
        if self.currency_id == btc:
            return self.amount
        company = self.company_id or self.env.company
        amount_company = self.currency_id._convert(
            self.amount, company.currency_id, company, fields.Date.context_today(self)
        )
        return company.currency_id._convert(
            amount_company, btc, company, fields.Date.context_today(self)
        )

    def action_generate_psbt(self):
        for rec in self:
            rec._generate_psbt()
        return True

    def _is_psbt_enabled(self):
        ICP = self.env["ir.config_parameter"].sudo()
        value = ICP.get_param("crypto.bitcoin_core.psbt_enabled")
        if value is None:
            value = os.environ.get("BITCOIN_CORE_PSBT_ENABLED", "")
        return str(value).lower() in {"1", "true", "yes", "on"}

    def _generate_psbt(self):
        self.ensure_one()
        if not self._is_psbt_enabled():
            raise UserError(
                self.env._(
                    "PSBT generation is disabled (crypto.bitcoin_core.psbt_enabled / BITCOIN_CORE_PSBT_ENABLED)."
                )
            )
        if self.state == "cancelled":
            raise UserError(self.env._("Cancelled PSBT cannot be generated."))
        if not self.destination_address:
            raise UserError(self.env._("Destination address is required."))
        btc = self._get_btc_currency()
        amount_btc = self._convert_to_btc()
        amount_btc = float(btc.round(amount_btc))
        if amount_btc <= 0:
            raise UserError(self.env._("BTC amount must be positive."))
        amount_sat = int(round(amount_btc * 100000000))
        if amount_sat <= 0:
            raise UserError(self.env._("BTC amount must be at least 1 satoshi."))
        core = self.env["crypto.bitcoin.core"]
        cfg = core._get_config()
        fee_rate = self.fee_rate_sat_vb
        if not fee_rate or fee_rate <= 0:
            fee_rate = self._estimate_fee_rate_sat_vb(core)
        utxos = self._get_spendable_utxos(core)
        selected, fee_sat, change_sat = self._select_utxos(utxos, amount_sat, fee_rate)
        send_sat = amount_sat - fee_sat if self.subtract_fee_from_amount else amount_sat
        if send_sat <= 0:
            raise UserError(self.env._("Amount is too small after subtracting fee."))
        try:
            psbt_b64, decoded = self._build_psbt(
                selected=selected,
                destination=self.destination_address.strip(),
                send_sat=send_sat,
                change_sat=change_sat,
                fee_sat=fee_sat,
                network=cfg.get("network") or "main",
            )
        except UserError:
            raise
        except Exception as exc:
            _logger.warning("PSBT generation failed for %s: %s", self.name, exc)
            self.write(
                {
                    "generation_error": str(exc),
                    "generated_at": fields.Datetime.now(),
                    "generated_by": self.env.user.id,
                }
            )
            raise
        filename = "%s.psbt" % (self.name or "psbt").replace("/", "-")
        self.write(
            {
                "state": "generated",
                "amount_btc": amount_btc,
                "psbt_base64": psbt_b64,
                "psbt_file": base64.b64encode(psbt_b64.encode("utf-8")).decode("ascii"),
                "psbt_filename": filename,
                "psbt_decoded": json.dumps(decoded, indent=2, default=str),
                "tx_fee_btc": fee_sat / 100000000,
                "change_position": 1 if change_sat > 0 else -1,
                "generation_error": False,
                "generated_at": fields.Datetime.now(),
                "generated_by": self.env.user.id,
            }
        )

    def _estimate_fee_rate_sat_vb(self, core):
        try:
            res = core.estimate_smart_fee(6, "CONSERVATIVE")
        except Exception as exc:
            raise UserError(
                self.env._(
                    "Fee rate was not specified and estimatesmartfee failed: %s. Set a fee rate manually.",
                    exc,
                )
            ) from exc
        feerate_btc_kvb = res.get("feerate") if isinstance(res, dict) else None
        if not feerate_btc_kvb:
            raise UserError(
                self.env._(
                    "Fee rate was not specified and Bitcoin Core could not estimate a fee. Set a fee rate manually."
                )
            )
        sat_vb = float(feerate_btc_kvb) * 100000
        if sat_vb <= 0:
            raise UserError(
                self.env._("Estimated fee rate is invalid. Set a fee rate manually.")
            )
        return sat_vb

    def _get_spendable_utxos(self, core):
        utxos = core.list_unspent(0, 9999999, [], True)
        if not utxos:
            raise UserError(
                self.env._(
                    "No spendable UTXOs found in the configured Bitcoin Core wallet."
                )
            )
        if self.xpub_id:
            allowed = set(self._get_xpub_addresses())
            if allowed:
                utxos = [u for u in utxos if u.get("address") in allowed]
        if not utxos:
            raise UserError(
                self.env._(
                    "No spendable UTXOs found for XPUB %s in the configured Bitcoin Core wallet. Ensure watch-only descriptors are imported and indexed.",
                    self.xpub_id.display_name or self.xpub_id.name,
                )
            )
        normalized = []
        for u in utxos:
            txid = u.get("txid")
            vout = u.get("vout")
            address = u.get("address")
            amount = u.get("amount")
            script_pub_key = u.get("scriptPubKey")
            if (
                not txid
                or vout is None
                or (not address)
                or (amount is None)
                or (not script_pub_key)
            ):
                continue
            amount_sat = int(round(float(amount) * 100000000))
            if amount_sat <= 0:
                continue
            normalized.append(
                {
                    "txid": txid,
                    "vout": int(vout),
                    "address": address,
                    "amount_sat": amount_sat,
                    "scriptPubKey": script_pub_key,
                    "desc": u.get("desc"),
                }
            )
        if not normalized:
            raise UserError(self.env._("No usable spendable UTXOs found."))
        normalized.sort(key=lambda u: u["amount_sat"], reverse=True)
        return normalized

    def _get_xpub_addresses(self):
        self.ensure_one()
        if not self.xpub_id:
            return []
        xpub = self.xpub_id
        addresses = []
        if hasattr(xpub, "get_all_derived_addresses"):
            try:
                addresses = xpub.get_all_derived_addresses() or []
            except Exception:
                _logger.warning(
                    "Failed to get derived addresses for XPUB %s",
                    xpub.id,
                    exc_info=True,
                )
        if not addresses and xpub.xpub:
            try:
                utils = self.env["crypto.investment.bip32.utils"]
                addr_type = xpub._get_address_type_from_path(
                    xpub.derivation_path or "m"
                )
                count = max(
                    int(xpub.gap_limit or get_gap_limit(self.env)),
                    get_gap_limit(self.env),
                )
                for change in (False, True):
                    derived = utils.derive_addresses_batch(
                        xpub.xpub,
                        start_index=0,
                        count=count,
                        change=change,
                        address_type=addr_type,
                    )
                    addresses.extend(
                        [d.get("address") for d in derived if d.get("address")]
                    )
            except Exception:
                _logger.warning(
                    "Failed to derive addresses for XPUB %s", xpub.id, exc_info=True
                )
        seen = set()
        result = []
        for addr in addresses:
            if addr and addr not in seen:
                seen.add(addr)
                result.append(addr)
        return result

    def _select_utxos(self, utxos, amount_sat, fee_rate_sat_vb):
        """Simple largest-first coin selection.

        Returns (selected_utxos, fee_sat, change_sat). Fee is estimated using a
        rough vsize model; this is conservative for common single-sig scripts.
        """
        if fee_rate_sat_vb <= 0:
            raise UserError(self.env._("Fee rate must be positive."))
        selected = []
        total = 0
        out_count = 2 if not self.subtract_fee_from_amount else 1
        for utxo in utxos:
            selected.append(utxo)
            total += utxo["amount_sat"]
            vbytes = int(11 + 68 * len(selected) + 31 * out_count)
            fee_sat = int(vbytes * fee_rate_sat_vb) + 1
            target = (
                amount_sat if self.subtract_fee_from_amount else amount_sat + fee_sat
            )
            if total >= target:
                if self.subtract_fee_from_amount:
                    send_sat = amount_sat - fee_sat
                    if send_sat <= 0:
                        raise UserError(
                            self.env._("Amount is too small after subtracting fee.")
                        )
                    return (selected, fee_sat, 0)
                change_sat = total - amount_sat - fee_sat
                if 0 < change_sat < 546:
                    fee_sat_no_change = fee_sat + change_sat
                    change_sat = 0
                    out_count = 1
                    vbytes = int(11 + 68 * len(selected) + 31 * out_count)
                    fee_sat = int(vbytes * fee_rate_sat_vb) + 1
                    if total < amount_sat + fee_sat:
                        continue
                    change_sat = total - amount_sat - fee_sat
                    if 0 < change_sat < 546:
                        change_sat = 0
                        fee_sat = total - amount_sat
                return (selected, fee_sat, max(change_sat, 0))
        raise UserError(
            self.env._(
                "Insufficient funds in watch-only wallet for XPUB/source. Needed ~%(needed)s sat plus fee; available %(available)s sat in selected UTXOs.",
                needed=amount_sat,
                available=total,
            )
        )

    def _build_psbt(
        self, selected, destination, send_sat, change_sat, fee_sat, network="main"
    ):
        """Build an unsigned PSBT using embit."""
        try:
            from embit import psbt, script
            from embit.networks import NETWORKS
            from embit.transaction import (
                Transaction,
                TransactionInput,
                TransactionOutput,
            )
        except Exception as exc:
            raise UserError(
                self.env._(
                    'Python dependency "embit" is required for PSBT generation: %s', exc
                )
            ) from exc
        if network not in NETWORKS:
            network = {
                "main": "main",
                "test": "test",
                "signet": "signet",
                "regtest": "regtest",
            }.get(network, "main")
        net = NETWORKS[network]
        if send_sat <= 0:
            raise UserError(self.env._("Send amount after fee is not positive."))
        tx_outputs = [
            TransactionOutput(send_sat, script.address_to_scriptpubkey(destination))
        ]
        change_address = None
        change_index = None
        if change_sat > 0:
            change_address, change_index = self._get_change_address()
            tx_outputs.append(
                TransactionOutput(
                    change_sat, script.address_to_scriptpubkey(change_address)
                )
            )
        tx_inputs = []
        for u in selected:
            txid_bytes = bytes.fromhex(u["txid"])
            script_sig = script.Script(b"") if hasattr(script, "Script") else b""
            try:
                tx_inputs.append(
                    TransactionInput(txid_bytes, u["vout"], script_sig, 4294967295)
                )
            except TypeError:
                from embit.transaction import OutPoint

                tx_inputs.append(
                    TransactionInput(
                        OutPoint(txid_bytes[::-1], u["vout"]), script_sig, 4294967295
                    )
                )
        tx = Transaction(version=2, vin=tx_inputs, vout=tx_outputs, locktime=0)
        p = psbt.PSBT(tx)
        xpub_obj = self.xpub_id
        for i, u in enumerate(selected):
            inp = p.inputs[i]
            spk_hex = u.get("scriptPubKey")
            spk = script.Script(bytes.fromhex(spk_hex))
            inp.witness_utxo = TransactionOutput(u["amount_sat"], spk)
            if spk.script_type() == "p2pkh" or spk.script_type() == "p2sh":
                try:
                    raw = self.env["crypto.bitcoin.core"].get_raw_transaction(
                        u["txid"], False
                    )
                    inp.non_witness_utxo = Transaction.from_string(raw)
                except Exception:
                    _logger.warning(
                        "Could not fetch non-witness UTXO for %s:%s",
                        u["txid"],
                        u["vout"],
                    )
            self._add_bip32_derivation(inp, u, xpub_obj, net)
        if change_sat > 0 and change_index is not None:
            out_scope = p.outputs[1]
            self._add_output_bip32_derivation(
                out_scope, change_address, change_index, xpub_obj, net
            )
        psbt_b64 = p.to_string()
        decoded = {
            "inputs": len(selected),
            "outputs": len(tx_outputs),
            "send_sat": send_sat,
            "change_sat": change_sat,
            "fee_sat": fee_sat,
            "network": network,
        }
        return (psbt_b64, decoded)

    def _get_change_address(self):
        """Get a change address from the XPUB. Uses next change index after scanned."""
        xpub = self.xpub_id
        if not xpub or not xpub.xpub:
            raise UserError(
                self.env._("Source XPUB is required to determine a change address.")
            )
        utils = self.env["crypto.investment.bip32.utils"]
        addr_type = xpub._get_address_type_from_path(xpub.derivation_path or "m")
        start = max(int(xpub.last_scanned_change_index or -1) + 1, 0)
        derived = utils.derive_addresses_batch(
            xpub.xpub, start_index=start, count=1, change=True, address_type=addr_type
        )
        if not derived or not derived[0].get("address"):
            raise UserError(self.env._("Could not derive a change address from XPUB."))
        return (derived[0]["address"], start)

    def _add_bip32_derivation(self, inp, utxo, xpub, net):
        """Attach BIP32 derivation info for signer (Nunchuk etc.)."""
        if not xpub or not xpub.xpub:
            return
        try:
            from embit import bip32
        except Exception:
            return
        try:
            xpub_obj = bip32.HDKey.from_base58(xpub.xpub)
        except Exception:
            return
        addr = utxo.get("address")
        idx, is_change = self._find_address_index(addr, xpub)
        if idx is None:
            return
        try:
            child = xpub_obj.derive([int(is_change), int(idx)])
            pub = child.key if child else None
        except Exception:
            pub = None
        if pub is None:
            return
        pub_bytes = pub.sec() if hasattr(pub, "sec") else bytes(pub)
        fp_hex = (
            (xpub.master_fingerprint or xpub.fingerprint or "").replace(" ", "").lower()
        )
        if len(fp_hex) != 8:
            return
        try:
            fp = bytes.fromhex(fp_hex)
        except Exception:
            return
        base_path = self._parse_derivation_path(xpub.derivation_path or "m")
        full_path = (
            base_path + [2147483648 * 0 + int(is_change), int(idx)] if False else None
        )
        origin = self._build_origin_path(xpub, is_change, idx)
        if origin is None:
            return
        try:
            from embit.bip32 import DerivationPath

            inp.bip32_derivations[pub] = DerivationPath(fp, origin)
        except Exception:
            try:
                inp.bip32_derivations[pub_bytes] = (fp, origin)
            except Exception:
                _logger.debug("Could not set bip32 derivation for %s", addr)

    def _add_output_bip32_derivation(self, out_scope, address, index, xpub, net):
        if not xpub or not xpub.xpub:
            return
        try:
            from embit import bip32
            from embit.bip32 import DerivationPath
        except Exception:
            return
        try:
            xpub_obj = bip32.HDKey.from_base58(xpub.xpub)
            child = xpub_obj.derive([1, int(index)])
            pub = child.key
        except Exception:
            return
        fp_hex = (
            (xpub.master_fingerprint or xpub.fingerprint or "").replace(" ", "").lower()
        )
        if len(fp_hex) != 8:
            return
        try:
            fp = bytes.fromhex(fp_hex)
        except Exception:
            return
        origin = self._build_origin_path(xpub, True, index)
        if origin is None:
            return
        try:
            out_scope.bip32_derivations[pub] = DerivationPath(fp, origin)
        except Exception:
            try:
                out_scope.bip32_derivations[pub.sec()] = (fp, origin)
            except Exception:
                _logger.debug("Could not set output bip32 derivation for %s", address)

    def _find_address_index(self, address, xpub):
        if not address or not xpub or (not xpub.xpub):
            return (None, False)
        utils = self.env["crypto.investment.bip32.utils"]
        addr_type = xpub._get_address_type_from_path(xpub.derivation_path or "m")
        limit = max(
            int(xpub.gap_limit or get_gap_limit(self.env)), get_gap_limit(self.env)
        )
        limit = max(
            limit,
            int(xpub.last_scanned_receive_index or -1) + 1,
            int(xpub.last_scanned_change_index or -1) + 1,
        )
        limit = min(limit + 20, 500)
        for change in (False, True):
            derived = utils.derive_addresses_batch(
                xpub.xpub,
                start_index=0,
                count=limit,
                change=change,
                address_type=addr_type,
            )
            for item in derived:
                if item.get("address") == address:
                    return (int(item.get("index", 0)), change)
        return (None, False)

    def _parse_derivation_path(self, path):
        """Parse derivation path like m/84'/0'/0' to list of ints (hardened = 0x80000000+n)."""
        if not path:
            return []
        path = path.strip()
        if path.lower() == "m":
            return []
        if path.lower().startswith("m/"):
            path = path[2:]
        parts = []
        for part in path.split("/"):
            part = part.strip()
            if not part:
                continue
            hardened = part.endswith("'") or part.endswith("h") or part.endswith("H")
            num = part.rstrip("'hH")
            if not num.isdigit():
                return []
            val = int(num)
            if hardened:
                val += 2147483648
            parts.append(val)
        return parts

    def _build_origin_path(self, xpub, is_change, index):
        base = self._parse_derivation_path(xpub.derivation_path or "m")
        if not base and xpub.key_type == "master":
            return None
        return base + [1 if is_change else 0, int(index)]

    def action_mark_signed(self):
        self.filtered(lambda r: r.state == "generated").write({"state": "signed"})

    def action_reset_draft(self):
        self.filtered(lambda r: r.state in {"generated", "signed", "cancelled"}).write(
            {
                "state": "draft",
                "psbt_base64": False,
                "psbt_file": False,
                "psbt_filename": False,
                "psbt_decoded": False,
                "tx_fee_btc": 0.0,
                "change_position": -1,
                "generation_error": False,
                "generated_at": False,
                "generated_by": False,
                "amount_btc": 0.0,
            }
        )

    def action_cancel(self):
        self.filtered(lambda r: r.state != "cancelled").write({"state": "cancelled"})


class CryptoInvestmentPsbtSchedule(models.Model):
    _name = "crypto.investment.psbt.schedule"
    _description = "Bitcoin PSBT Schedule"
    _order = "next_run asc, id desc"
    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    xpub_id = fields.Many2one(
        "crypto.investment.xpub",
        string="Source XPUB",
        required=True,
        domain="[('asset_type', '=', 'btc')]",
    )
    holding_id = fields.Many2one(
        "crypto.investment.holding",
        string="Holding",
        domain="[('asset_id.blockchain', 'ilike', 'bitcoin')]",
    )
    destination_address = fields.Char(required=True)
    amount = fields.Monetary(required=True, currency_field="currency_id")
    currency_id = fields.Many2one(
        "res.currency",
        string="Currency",
        required=True,
        default=lambda self: self.env.ref("base.THB", raise_if_not_found=False)
        or self.env.company.currency_id,
    )
    day_of_month = fields.Integer(string="Day of Month", default=1, required=True)
    fee_rate_sat_vb = fields.Float(string="Fee Rate (sat/vB)", digits=(16, 3))
    subtract_fee_from_amount = fields.Boolean()
    next_run = fields.Date(required=True)
    last_run = fields.Date(readonly=True)
    last_psbt_id = fields.Many2one(
        "crypto.investment.psbt", string="Last PSBT", readonly=True
    )
    note = fields.Text(string="Notes")

    @api.constrains("day_of_month")
    def _check_day_of_month(self):
        for rec in self:
            if rec.day_of_month < 1 or rec.day_of_month > 28:
                raise ValidationError(
                    self.env._(
                        "Day of month must be between 1 and 28 for predictable monthly scheduling."
                    )
                )

    @api.constrains("amount")
    def _check_amount(self):
        for rec in self:
            if rec.amount <= 0:
                raise ValidationError(self.env._("Amount must be positive."))

    @api.onchange("xpub_id")
    def _onchange_xpub_id(self):
        for rec in self:
            if rec.xpub_id and rec.xpub_id.holding_id and (not rec.holding_id):
                rec.holding_id = rec.xpub_id.holding_id

    def _compute_next_run(self, from_date):
        self.ensure_one()
        run_date = from_date + relativedelta(months=1)
        try:
            return run_date.replace(day=self.day_of_month)
        except ValueError:
            return run_date.replace(day=1)

    def _create_scheduled_psbt(self):
        self.ensure_one()
        Psbt = self.env["crypto.investment.psbt"].sudo()
        psbt = Psbt.create(
            {
                "company_id": self.company_id.id,
                "xpub_id": self.xpub_id.id,
                "holding_id": self.holding_id.id,
                "destination_address": self.destination_address.strip(),
                "amount": self.amount,
                "currency_id": self.currency_id.id,
                "fee_rate_sat_vb": self.fee_rate_sat_vb,
                "subtract_fee_from_amount": self.subtract_fee_from_amount,
                "schedule_id": self.id,
                "note": self.note,
            }
        )
        psbt._generate_psbt()
        return psbt

    @api.model
    def cron_generate_scheduled_psbts(self):
        today = fields.Date.context_today(self)
        schedules = self.search([("active", "=", True), ("next_run", "<=", today)])
        for schedule in schedules:
            try:
                psbt = schedule._create_scheduled_psbt()
                schedule.write(
                    {
                        "last_run": today,
                        "last_psbt_id": psbt.id,
                        "next_run": schedule._compute_next_run(
                            schedule.next_run or today
                        ),
                    }
                )
            except Exception:
                _logger.exception(
                    "Failed to generate scheduled PSBT for schedule %s", schedule.id
                )
