"""Read-only Bitcoin Core RPC adapter.

This adapter is intentionally restricted to a small allowlist of RPC methods
needed for watch-only XPUB/on-chain import and node readiness checks. It must
not be used for spending, key import of private material, or node mutation.
"""

import logging
import os

import requests
from requests.auth import HTTPBasicAuth

from odoo import api, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)
READ_RPC_ALLOWLIST = {
    "getblockchaininfo",
    "getnetworkinfo",
    "getindexinfo",
    "getmempoolinfo",
    "uptime",
    "getbestblockhash",
    "getblockhash",
    "getblockheader",
    "getblock",
    "getrawtransaction",
    "getdescriptorinfo",
    "deriveaddresses",
    "getwalletinfo",
    "listwallets",
    "listdescriptors",
    "listsinceblock",
    "gettransaction",
    "getbalances",
    "listunspent",
    "scantxoutset",
    "estimatesmartfee",
}
MUTATING_RPC_DENYLIST = {
    "sendrawtransaction",
    "sendtoaddress",
    "sendmany",
    "sendall",
    "signrawtransactionwithkey",
    "signrawtransactionwithwallet",
    "importprivkey",
    "importdescriptors",
    "importaddress",
    "importpubkey",
    "loadwallet",
    "unloadwallet",
    "createwallet",
    "encryptwallet",
    "walletpassphrase",
    "walletpassphrasechange",
    "abandontransaction",
    "backupwallet",
    "dumpprivkey",
    "dumpwallet",
    "keypoolrefill",
    "stop",
}


class CryptoBitcoinCore(models.AbstractModel):
    _name = "crypto.bitcoin.core"
    _description = "Bitcoin Core RPC (read-only)"

    @api.model
    def _get_config(self):
        ICP = self.env["ir.config_parameter"].sudo()
        url = ICP.get_param("crypto.bitcoin_core.url") or os.environ.get(
            "BITCOIN_CORE_RPC_URL", ""
        )
        rpc_user = ICP.get_param("crypto.bitcoin_core.rpc_user") or os.environ.get(
            "BITCOIN_CORE_RPC_USER", ""
        )
        rpc_password = ICP.get_param(
            "crypto.bitcoin_core.rpc_password"
        ) or os.environ.get("BITCOIN_CORE_RPC_PASSWORD", "")
        network = ICP.get_param("crypto.bitcoin_core.network") or os.environ.get(
            "BITCOIN_CORE_NETWORK", "main"
        )
        wallet = ICP.get_param("crypto.bitcoin_core.wallet") or os.environ.get(
            "BITCOIN_CORE_WALLET", ""
        )
        timeout = float(
            ICP.get_param("crypto.bitcoin_core.timeout")
            or os.environ.get("BITCOIN_CORE_RPC_TIMEOUT", "15")
        )
        if not url:
            raise UserError(
                self.env._(
                    "Bitcoin Core RPC URL is not configured (crypto.bitcoin_core.url)."
                )
            )
        return {
            "url": url.rstrip("/"),
            "rpc_user": rpc_user,
            "rpc_password": rpc_password,
            "network": network,
            "wallet": wallet,
            "timeout": timeout,
        }

    @api.model
    def _rpc_call(self, method, params=None, wallet=None, allow_mutating=False):
        if method in MUTATING_RPC_DENYLIST:
            raise ValidationError(
                self.env._("Bitcoin Core RPC method %s is not allowed.", method)
            )
        if not allow_mutating and method not in READ_RPC_ALLOWLIST:
            raise ValidationError(
                self.env._(
                    "Bitcoin Core RPC method %s is not in the read allowlist.", method
                )
            )
        cfg = self._get_config()
        wallet_name = wallet if wallet is not None else cfg["wallet"]
        base_url = cfg["url"]
        endpoint = "%s/wallet/%s" % (base_url, wallet_name) if wallet_name else base_url
        auth = None
        if cfg["rpc_user"] or cfg["rpc_password"]:
            auth = HTTPBasicAuth(cfg["rpc_user"], cfg["rpc_password"])
        payload = {
            "jsonrpc": "1.0",
            "id": "odoo-crypto-bitcoin-core",
            "method": method,
            "params": params or [],
        }
        try:
            resp = requests.post(
                endpoint, json=payload, auth=auth, timeout=cfg["timeout"]
            )
        except requests.RequestException as exc:
            _logger.warning("Bitcoin Core RPC %s failed: %s", method, exc)
            raise UserError(
                self.env._(
                    "Bitcoin Core RPC %(method)s failed: %(error)s",
                    method=method,
                    error=exc,
                )
            ) from exc
        if resp.status_code >= 400:
            body = resp.text[:500]
            raise UserError(
                self.env._(
                    "Bitcoin Core RPC %(method)s returned %(status)s: %(body)s",
                    method=method,
                    status=resp.status_code,
                    body=body,
                )
            )
        try:
            data = resp.json()
        except ValueError as exc:
            raise UserError(
                self.env._("Bitcoin Core RPC %s returned invalid JSON", method)
            ) from exc
        if data.get("error"):
            raise UserError(
                self.env._(
                    "Bitcoin Core RPC %(method)s error: %(error)s",
                    method=method,
                    error=data["error"],
                )
            )
        return data.get("result")

    @api.model
    def get_blockchain_info(self):
        return self._rpc_call("getblockchaininfo")

    @api.model
    def get_network_info(self):
        return self._rpc_call("getnetworkinfo")

    @api.model
    def get_index_info(self):
        return self._rpc_call("getindexinfo")

    @api.model
    def get_mempool_info(self):
        return self._rpc_call("getmempoolinfo")

    @api.model
    def get_best_block_hash(self):
        return self._rpc_call("getbestblockhash")

    @api.model
    def get_block_header(self, blockhash, verbose=True):
        return self._rpc_call("getblockheader", [blockhash, verbose])

    @api.model
    def get_raw_transaction(self, txid, verbose=True, blockhash=None):
        params = [txid, verbose]
        if blockhash:
            params.append(blockhash)
        return self._rpc_call("getrawtransaction", params)

    @api.model
    def get_descriptor_info(self, descriptor):
        return self._rpc_call("getdescriptorinfo", [descriptor])

    @api.model
    def derive_addresses(self, descriptor, range_spec=None):
        params = [descriptor]
        if range_spec is not None:
            params.append(range_spec)
        return self._rpc_call("deriveaddresses", params)

    @api.model
    def list_since_block(
        self,
        blockhash=None,
        target_confirmations=1,
        include_watchonly=True,
        include_removed=True,
        wallet=None,
    ):
        params = [blockhash, target_confirmations, include_watchonly, include_removed]
        return self._rpc_call("listsinceblock", params, wallet=wallet)

    @api.model
    def get_transaction(self, txid, include_watchonly=True, wallet=None):
        return self._rpc_call(
            "gettransaction", [txid, include_watchonly], wallet=wallet
        )

    @api.model
    def get_wallet_info(self, wallet=None):
        return self._rpc_call("getwalletinfo", wallet=wallet)

    @api.model
    def list_wallets(self):
        return self._rpc_call("listwallets")

    @api.model
    def list_unspent(
        self,
        minconf=0,
        maxconf=9999999,
        addresses=None,
        include_unsafe=True,
        query_options=None,
        wallet=None,
    ):
        params = [minconf, maxconf, addresses or [], include_unsafe]
        if query_options is not None:
            params.append(query_options)
        return self._rpc_call("listunspent", params, wallet=wallet)

    @api.model
    def estimate_smart_fee(self, conf_target=6, estimate_mode="CONSERVATIVE"):
        return self._rpc_call("estimatesmartfee", [conf_target, estimate_mode])

    @api.model
    def check_readiness(self, require_wallet=False, required_indexes=None):
        """Fail-closed readiness checks for on-chain import.

        Returns a dict with status details; raises UserError on hard failures.
        """
        required_indexes = required_indexes or ["txindex"]
        info = self.get_blockchain_info()
        chain = info.get("chain")
        cfg = self._get_config()
        expected = cfg["network"]
        if expected and chain != expected:
            raise UserError(
                self.env._(
                    "Bitcoin Core chain %(chain)s does not match configured network %(expected)s.",
                    chain=chain,
                    expected=expected,
                )
            )
        if info.get("initialblockdownload"):
            raise UserError(self.env._("Bitcoin Core is in initial block download."))
        if info.get("blocks", 0) <= 0:
            raise UserError(self.env._("Bitcoin Core has no blocks."))
        if info.get("verificationprogress", 0) < 0.999999:
            raise UserError(
                self.env._(
                    "Bitcoin Core verification progress is not complete: %s",
                    info.get("verificationprogress"),
                )
            )
        index_info = self.get_index_info()
        for index_name in required_indexes:
            state = index_info.get(index_name, {})
            if not state.get("synced"):
                raise UserError(
                    self.env._("Bitcoin Core index %s is not synced.", index_name)
                )
        wallet_info = None
        if require_wallet or cfg.get("wallet"):
            wallets = self.list_wallets()
            if cfg.get("wallet") and cfg["wallet"] not in wallets:
                raise UserError(
                    self.env._(
                        "Configured Bitcoin Core wallet %s is not loaded.",
                        cfg["wallet"],
                    )
                )
            wallet_info = self.get_wallet_info() if cfg.get("wallet") else None
            if require_wallet and (not wallet_info):
                raise UserError(
                    self.env._(
                        "Bitcoin Core watch-only wallet is required but not configured/loaded."
                    )
                )
        return {
            "chain": chain,
            "blocks": info.get("blocks"),
            "headers": info.get("headers"),
            "verificationprogress": info.get("verificationprogress"),
            "ibd": info.get("initialblockdownload"),
            "indexes": index_info,
            "wallet": wallet_info,
        }

    @api.model
    def verify_descriptor_addresses(
        self, descriptor, expected_addresses, range_spec=None
    ):
        """Verify derived addresses against Bitcoin Core deriveaddresses."""
        info = self.get_descriptor_info(descriptor)
        if not info.get("isvalid"):
            raise UserError(self.env._("Descriptor is invalid: %s", info))
        derived = self.derive_addresses(descriptor, range_spec=range_spec)
        expected = list(expected_addresses)
        if len(derived) != len(expected):
            return {
                "ok": False,
                "reason": "length_mismatch",
                "derived": derived,
                "expected": expected,
            }
        for d, e in zip(derived, expected, strict=False):
            if d != e:
                return {
                    "ok": False,
                    "reason": "mismatch",
                    "derived": derived,
                    "expected": expected,
                }
        return {"ok": True, "derived": derived, "expected": expected}
