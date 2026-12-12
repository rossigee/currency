import hashlib
import json
import logging
import os

import requests

from odoo import api, models

_logger = logging.getLogger(__name__)


def _address_to_scripthash(address):
    """Convert a BTC address to a script hash for Electrum protocol.

    The script hash is SHA256 of the scriptPubKey, reversed.
    """
    if address.startswith("1"):
        decoded = _base58_decode(address)
        pubkeyhash = decoded[1:21]
        script = bytes([118, 169, 20]) + pubkeyhash + bytes([136, 172])
    elif address.startswith("3"):
        decoded = _base58_decode(address)
        scripthash = decoded[1:21]
        script = bytes([169, 20]) + scripthash + bytes([135])
    elif address.startswith("bc1"):
        witness_program = _bech32_decode(address)
        if len(witness_program) == 20:
            script = bytes([0, 20]) + witness_program
        else:
            script = bytes([0, 32]) + witness_program
    else:
        return None
    return hashlib.sha256(script).digest()[::-1].hex()


def _base58_decode(s):
    """Decode a base58-encoded string."""
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    n = 0
    for c in s:
        n = n * 58 + alphabet.index(c)
    hex_str = format(n, "x").zfill(42)
    return bytes.fromhex(hex_str)


def _bech32_decode(address):
    """Minimal bech32 decode for bc1 addresses."""
    charset = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
    data = []
    for c in address[3:]:
        if c in charset:
            data.append(charset.index(c))
    witness_bits = []
    for d in data[1:-6]:
        witness_bits.extend([int(b) for b in format(d, "05b")])
    witness_bytes = []
    for i in range(0, len(witness_bits), 8):
        byte_bits = witness_bits[i : i + 8]
        if len(byte_bits) == 8:
            witness_bytes.append(sum((b << 7 - j for j, b in enumerate(byte_bits))))
    return bytes(witness_bytes)


class CryptoBlockchainAPI(models.AbstractModel):
    _name = "crypto.blockchain.api"
    _description = "Blockchain API Client for Crypto Data"

    def _get_electrum_url(self):
        """Get Electrum server URL from config or environment."""
        url = self.env["ir.config_parameter"].sudo().get_param("crypto.electrum.url")
        if not url:
            url = os.environ.get("ELECTRUM_URL", "")
        return url.rstrip("/") if url else None

    def _electrum_call(self, method, params=None):
        """Make a JSON-RPC call to Electrum server via TCP socket."""
        import socket

        url = self._get_electrum_url()
        if not url:
            return None
        if url.startswith("tcp://"):
            url = url[6:]
        elif url.startswith("http://"):
            url = url[7:]
        elif url.startswith("https://"):
            url = url[8:]
        if ":" in url:
            host, port = url.rsplit(":", 1)
            port = int(port)
        else:
            host = url
            port = 50001
        try:
            payload = {
                "jsonrpc": "2.0",
                "method": method,
                "params": params or [],
                "id": 1,
            }
            message = json.dumps(payload) + "\n"
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(10)
            sock.connect((host, port))
            sock.sendall(message.encode())
            response_data = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                response_data += chunk
                if b"\n" in response_data:
                    break
            sock.close()
            response_text = response_data.decode().strip()
            data = json.loads(response_text)
            return data.get("result")
        except Exception as e:
            _logger.error(f"Electrum call {method} failed: {e!s}")
            return None

    @api.model
    def get_btc_balance(self, address):
        """Get BTC balance - uses Electrum if configured, else BlockCypher"""
        electrum_url = self._get_electrum_url()
        if electrum_url:
            scripthash = _address_to_scripthash(address)
            if not scripthash:
                _logger.warning(f"Cannot convert address {address} to scripthash")
                return {"success": False, "error": "Invalid address format"}
            result = self._electrum_call(
                "blockchain.scripthash.get_balance", [scripthash]
            )
            if result is None:
                return {"success": False, "error": "Electrum call failed"}
            confirmed = result.get("confirmed", 0)
            unconfirmed = result.get("unconfirmed", 0)
            return {
                "balance": (confirmed + unconfirmed) / 100000000,
                "confirmed_balance": confirmed / 100000000,
                "unconfirmed_balance": unconfirmed / 100000000,
                "total_received": 0,
                "total_sent": 0,
                "tx_count": 0,
                "success": True,
            }
        try:
            url = f"https://api.blockcypher.com/v1/btc/main/addrs/{address}/balance"
            response = requests.get(url, timeout=10)
            response.raise_for_status()
            data = response.json()
            balance_btc = data.get("balance", 0) / 100000000
            return {
                "balance": balance_btc,
                "confirmed_balance": data.get("final_balance", 0) / 100000000,
                "unconfirmed_balance": data.get("unconfirmed_balance", 0) / 100000000,
                "total_received": data.get("total_received", 0) / 100000000,
                "total_sent": data.get("total_sent", 0) / 100000000,
                "tx_count": data.get("n_tx", 0),
                "success": True,
            }
        except Exception as e:
            _logger.error(f"BlockCypher API error for BTC address {address}: {e!s}")
            return {"success": False, "error": str(e)}

    @api.model
    def get_btc_transactions(self, address, limit=50):
        """Get recent BTC transactions - uses Electrum if configured, else BlockCypher"""
        electrum_url = self._get_electrum_url()
        if electrum_url:
            scripthash = _address_to_scripthash(address)
            if not scripthash:
                _logger.warning(f"Cannot convert address {address} to scripthash")
                return {"success": False, "error": "Invalid address format"}
            result = self._electrum_call(
                "blockchain.scripthash.get_history", [scripthash]
            )
            if result is None:
                return {"success": False, "error": "Electrum call failed"}
            transactions = []
            for tx in result[:limit]:
                tx_hash = tx.get("tx_hash")
                height = tx.get("height", 0)
                tx_details = self._electrum_call(
                    "blockchain.transaction.get", [tx_hash]
                )
                transaction = {
                    "tx_hash": tx_hash,
                    "timestamp": height,
                    "confirmations": 0,
                    "fees": 0,
                    "inputs": [],
                    "outputs": [],
                    "height": height,
                }
                if tx_details:
                    transaction["hex"] = tx_details
                transactions.append(transaction)
            return {"success": True, "transactions": transactions}
        try:
            url = f"https://api.blockcypher.com/v1/btc/main/addrs/{address}/full"
            params = {"limit": limit}
            response = requests.get(url, params=params, timeout=15)
            response.raise_for_status()
            data = response.json()
            transactions = []
            for tx in data.get("txs", []):
                transaction = {
                    "tx_hash": tx.get("hash"),
                    "timestamp": tx.get("confirmed", tx.get("received")),
                    "confirmations": tx.get("confirmations", 0),
                    "fees": tx.get("fees", 0) / 100000000,
                    "inputs": [],
                    "outputs": [],
                }
                for inp in tx.get("inputs", []):
                    if inp.get("addresses"):
                        transaction["inputs"].append(
                            {
                                "address": inp["addresses"][0],
                                "value": inp.get("output_value", 0) / 100000000,
                            }
                        )
                for out in tx.get("outputs", []):
                    if out.get("addresses"):
                        transaction["outputs"].append(
                            {
                                "address": out["addresses"][0],
                                "value": out.get("value", 0) / 100000000,
                            }
                        )
                transactions.append(transaction)
            return {"success": True, "transactions": transactions}
        except Exception as e:
            _logger.error(
                f"BlockCypher API error getting BTC transactions for {address}: {e!s}"
            )
            return {"success": False, "error": str(e)}

    @api.model
    def get_eth_balance(self, address, api_key=None):
        """Get ETH balance from Etherscan API"""
        try:
            url = "https://api.etherscan.io/api"
            params = {
                "module": "account",
                "action": "balance",
                "address": address,
                "tag": "latest",
            }
            if api_key:
                params["apikey"] = api_key
            response = requests.get(url, params=params, timeout=10)
            response.raise_for_status()
            data = response.json()
            if data.get("status") == "1":
                balance_eth = int(data.get("result", 0)) / 1000000000000000000
                return {"balance": balance_eth, "success": True}
            else:
                return {"success": False, "error": data.get("message", "API error")}
        except Exception as e:
            _logger.error(f"Etherscan API error for ETH address {address}: {e!s}")
            return {"success": False, "error": str(e)}

    @api.model
    def get_eth_transactions(self, address, limit=50, api_key=None):
        """Get recent ETH transactions from Etherscan API"""
        try:
            url = "https://api.etherscan.io/api"
            params = {
                "module": "account",
                "action": "txlist",
                "address": address,
                "startblock": 0,
                "endblock": 99999999,
                "page": 1,
                "offset": limit,
                "sort": "desc",
            }
            if api_key:
                params["apikey"] = api_key
            response = requests.get(url, params=params, timeout=15)
            response.raise_for_status()
            data = response.json()
            if data.get("status") == "1":
                transactions = []
                for tx in data.get("result", []):
                    transaction = {
                        "tx_hash": tx.get("hash"),
                        "timestamp": int(tx.get("timeStamp", 0)),
                        "block_number": int(tx.get("blockNumber", 0)),
                        "from_address": tx.get("from"),
                        "to_address": tx.get("to"),
                        "value": int(tx.get("value", 0)) / 1000000000000000000,
                        "gas_used": int(tx.get("gasUsed", 0)),
                        "gas_price": int(tx.get("gasPrice", 0)) / 1000000000000000000,
                        "confirmations": int(tx.get("confirmations", 0)),
                        "success": tx.get("txreceipt_status") == "1",
                    }
                    transactions.append(transaction)
                return {"success": True, "transactions": transactions}
            else:
                return {"success": False, "error": data.get("message", "API error")}
        except Exception as e:
            _logger.error(
                f"Etherscan API error getting ETH transactions for {address}: {e!s}"
            )
            return {"success": False, "error": str(e)}

    @api.model
    def validate_address(self, address, asset_type="btc"):
        """Basic address validation"""
        if not address:
            return False
        if asset_type == "btc":
            return address.startswith(("1", "3", "bc1"))
        elif asset_type == "eth":
            import re

            return bool(re.match("^0x[a-fA-F0-9]{40}$", address))
        else:
            return True
