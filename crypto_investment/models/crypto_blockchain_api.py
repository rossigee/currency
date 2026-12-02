# -*- coding: utf-8 -*-
from odoo import models, api
from odoo.exceptions import ValidationError
import os
import json
import hashlib
import requests
import logging

_logger = logging.getLogger(__name__)


def _address_to_scripthash(address):
    """Convert a BTC address to a script hash for Electrum protocol.
    
    The script hash is SHA256 of the scriptPubKey, reversed.
    """
    # Determine script type from address format
    if address.startswith('1'):
        # P2PKH: OP_DUP OP_HASH160 <20 bytes> OP_EQUALVERIFY OP_CHECKSIG
        # For simplicity, decode base58 and extract pubkeyhash
        decoded = _base58_decode(address)
        pubkeyhash = decoded[1:21]
        script = bytes([0x76, 0xa9, 0x14]) + pubkeyhash + bytes([0x88, 0xac])
    elif address.startswith('3'):
        # P2SH: OP_HASH160 <20 bytes> OP_EQUAL
        decoded = _base58_decode(address)
        scripthash = decoded[1:21]
        script = bytes([0xa9, 0x14]) + scripthash + bytes([0x87])
    elif address.startswith('bc1'):
        # Bech32 - decode witness program
        witness_program = _bech32_decode(address)
        if len(witness_program) == 20:
            # P2WPKH: OP_0 <20 bytes>
            script = bytes([0x00, 0x14]) + witness_program
        else:
            # P2WSH: OP_0 <32 bytes>
            script = bytes([0x00, 0x20]) + witness_program
    else:
        # Unknown format - return None
        return None
    
    return hashlib.sha256(script).digest()[::-1].hex()


def _base58_decode(s):
    """Decode a base58-encoded string."""
    alphabet = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
    n = 0
    for c in s:
        n = n * 58 + alphabet.index(c)
    # Convert to bytes
    hex_str = format(n, 'x').zfill(42)  # 21 bytes = 42 hex chars
    return bytes.fromhex(hex_str)


def _bech32_decode(address):
    """Minimal bech32 decode for bc1 addresses."""
    charset = 'qpzry9x8gf2tvdw0s3jn54khce6mua7l'
    data = []
    for c in address[3:]:  # Skip 'bc1'
        if c in charset:
            data.append(charset.index(c))
    # Extract witness program (simplified - skip checksum validation)
    witness_bits = []
    for d in data[1:-6]:  # Skip HRP 'bc' version and checksum
        witness_bits.extend([int(b) for b in format(d, '05b')])
    # Convert 5-bit groups to 8-bit bytes
    witness_bytes = []
    for i in range(0, len(witness_bits), 8):
        byte_bits = witness_bits[i:i+8]
        if len(byte_bits) == 8:
            witness_bytes.append(sum(b << (7-j) for j, b in enumerate(byte_bits)))
    return bytes(witness_bytes)


class CryptoBlockchainAPI(models.AbstractModel):
    _name = 'crypto.blockchain.api'
    _description = 'Blockchain API Client for Crypto Data'

    def _get_electrum_url(self):
        """Get Electrum server URL from config or environment."""
        url = self.env['ir.config_parameter'].sudo().get_param('crypto.electrum.url')
        if not url:
            url = os.environ.get('ELECTRUM_URL', '')
        return url.rstrip('/') if url else None

    def _electrum_call(self, method, params=None):
        """Make a JSON-RPC call to Electrum server via TCP socket."""
        import socket
        
        url = self._get_electrum_url()
        if not url:
            return None
        
        # Parse URL (expect tcp://host:port or just host:port)
        if url.startswith('tcp://'):
            url = url[6:]
        elif url.startswith('http://'):
            url = url[7:]
        elif url.startswith('https://'):
            url = url[8:]
        
        if ':' in url:
            host, port = url.rsplit(':', 1)
            port = int(port)
        else:
            host = url
            port = 50001
        
        try:
            payload = {
                'jsonrpc': '2.0',
                'method': method,
                'params': params or [],
                'id': 1
            }
            # Electrum uses newline-delimited JSON over TCP
            message = json.dumps(payload) + '\n'
            
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(10)
            sock.connect((host, port))
            sock.sendall(message.encode())
            
            # Read response
            response_data = b''
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                response_data += chunk
                if b'\n' in response_data:
                    break
            sock.close()
            
            response_text = response_data.decode().strip()
            data = json.loads(response_text)
            return data.get('result')
        except Exception as e:
            _logger.error(f"Electrum call {method} failed: {str(e)}")
            return None

    @api.model
    def get_btc_balance(self, address):
        """Get BTC balance - uses Electrum if configured, else BlockCypher"""
        electrum_url = self._get_electrum_url()
        
        if electrum_url:
            # Use Electrum protocol
            scripthash = _address_to_scripthash(address)
            if not scripthash:
                _logger.warning(f"Cannot convert address {address} to scripthash")
                return {'success': False, 'error': 'Invalid address format'}
            
            result = self._electrum_call('blockchain.scripthash.get_balance', [scripthash])
            if result is None:
                return {'success': False, 'error': 'Electrum call failed'}
            
            confirmed = result.get('confirmed', 0)
            unconfirmed = result.get('unconfirmed', 0)
            
            return {
                'balance': (confirmed + unconfirmed) / 100000000,
                'confirmed_balance': confirmed / 100000000,
                'unconfirmed_balance': unconfirmed / 100000000,
                'total_received': 0,  # Electrum doesn't provide this directly
                'total_sent': 0,
                'tx_count': 0,
                'success': True
            }
        
        # Fall back to BlockCypher
        try:
            url = f"https://api.blockcypher.com/v1/btc/main/addrs/{address}/balance"
            response = requests.get(url, timeout=10)
            response.raise_for_status()
            data = response.json()

            # Convert satoshis to BTC
            balance_btc = data.get('balance', 0) / 100000000
            return {
                'balance': balance_btc,
                'confirmed_balance': data.get('final_balance', 0) / 100000000,
                'unconfirmed_balance': data.get('unconfirmed_balance', 0) / 100000000,
                'total_received': data.get('total_received', 0) / 100000000,
                'total_sent': data.get('total_sent', 0) / 100000000,
                'tx_count': data.get('n_tx', 0),
                'success': True
            }
        except Exception as e:
            _logger.error(f"BlockCypher API error for BTC address {address}: {str(e)}")
            return {'success': False, 'error': str(e)}

    @api.model
    def get_btc_transactions(self, address, limit=50):
        """Get recent BTC transactions - uses Electrum if configured, else BlockCypher"""
        electrum_url = self._get_electrum_url()
        
        if electrum_url:
            # Use Electrum protocol
            scripthash = _address_to_scripthash(address)
            if not scripthash:
                _logger.warning(f"Cannot convert address {address} to scripthash")
                return {'success': False, 'error': 'Invalid address format'}
            
            result = self._electrum_call('blockchain.scripthash.get_history', [scripthash])
            if result is None:
                return {'success': False, 'error': 'Electrum call failed'}
            
            transactions = []
            for tx in result[:limit]:
                tx_hash = tx.get('tx_hash')
                height = tx.get('height', 0)
                
                # Get transaction details
                tx_details = self._electrum_call('blockchain.transaction.get', [tx_hash])
                
                transaction = {
                    'tx_hash': tx_hash,
                    'timestamp': height,  # Use height as proxy for sorting
                    'confirmations': 0,
                    'fees': 0,
                    'inputs': [],
                    'outputs': [],
                    'height': height,
                }
                
                if tx_details:
                    transaction['hex'] = tx_details
                
                transactions.append(transaction)
            
            return {'success': True, 'transactions': transactions}
        
        # Fall back to BlockCypher
        try:
            url = f"https://api.blockcypher.com/v1/btc/main/addrs/{address}/full"
            params = {'limit': limit}
            response = requests.get(url, params=params, timeout=15)
            response.raise_for_status()
            data = response.json()

            transactions = []
            for tx in data.get('txs', []):
                # Convert transaction data
                transaction = {
                    'tx_hash': tx.get('hash'),
                    'timestamp': tx.get('confirmed', tx.get('received')),
                    'confirmations': tx.get('confirmations', 0),
                    'fees': tx.get('fees', 0) / 100000000,  # Convert to BTC
                    'inputs': [],
                    'outputs': [],
                }

                # Process inputs
                for inp in tx.get('inputs', []):
                    if inp.get('addresses'):
                        transaction['inputs'].append({
                            'address': inp['addresses'][0],
                            'value': inp.get('output_value', 0) / 100000000
                        })

                # Process outputs
                for out in tx.get('outputs', []):
                    if out.get('addresses'):
                        transaction['outputs'].append({
                            'address': out['addresses'][0],
                            'value': out.get('value', 0) / 100000000
                        })

                transactions.append(transaction)

            return {'success': True, 'transactions': transactions}
        except Exception as e:
            _logger.error(f"BlockCypher API error getting BTC transactions for {address}: {str(e)}")
            return {'success': False, 'error': str(e)}

    @api.model
    def get_eth_balance(self, address, api_key=None):
        """Get ETH balance from Etherscan API"""
        try:
            url = "https://api.etherscan.io/api"
            params = {
                'module': 'account',
                'action': 'balance',
                'address': address,
                'tag': 'latest'
            }
            if api_key:
                params['apikey'] = api_key

            response = requests.get(url, params=params, timeout=10)
            response.raise_for_status()
            data = response.json()

            if data.get('status') == '1':
                # Convert wei to ETH
                balance_eth = int(data.get('result', 0)) / 1000000000000000000
                return {
                    'balance': balance_eth,
                    'success': True
                }
            else:
                return {'success': False, 'error': data.get('message', 'API error')}
        except Exception as e:
            _logger.error(f"Etherscan API error for ETH address {address}: {str(e)}")
            return {'success': False, 'error': str(e)}

    @api.model
    def get_eth_transactions(self, address, limit=50, api_key=None):
        """Get recent ETH transactions from Etherscan API"""
        try:
            url = "https://api.etherscan.io/api"
            params = {
                'module': 'account',
                'action': 'txlist',
                'address': address,
                'startblock': 0,
                'endblock': 99999999,
                'page': 1,
                'offset': limit,
                'sort': 'desc'
            }
            if api_key:
                params['apikey'] = api_key

            response = requests.get(url, params=params, timeout=15)
            response.raise_for_status()
            data = response.json()

            if data.get('status') == '1':
                transactions = []
                for tx in data.get('result', []):
                    transaction = {
                        'tx_hash': tx.get('hash'),
                        'timestamp': int(tx.get('timeStamp', 0)),
                        'block_number': int(tx.get('blockNumber', 0)),
                        'from_address': tx.get('from'),
                        'to_address': tx.get('to'),
                        'value': int(tx.get('value', 0)) / 1000000000000000000,  # Convert to ETH
                        'gas_used': int(tx.get('gasUsed', 0)),
                        'gas_price': int(tx.get('gasPrice', 0)) / 1000000000000000000,  # Convert to ETH
                        'confirmations': int(tx.get('confirmations', 0)),
                        'success': tx.get('txreceipt_status') == '1'
                    }
                    transactions.append(transaction)

                return {'success': True, 'transactions': transactions}
            else:
                return {'success': False, 'error': data.get('message', 'API error')}
        except Exception as e:
            _logger.error(f"Etherscan API error getting ETH transactions for {address}: {str(e)}")
            return {'success': False, 'error': str(e)}

    @api.model
    def validate_address(self, address, asset_type='btc'):
        """Basic address validation"""
        if not address:
            return False

        if asset_type == 'btc':
            # Basic BTC address validation (starts with 1, 3, or bc1)
            return address.startswith(('1', '3', 'bc1'))
        elif asset_type == 'eth':
            # Basic ETH address validation (0x followed by 40 hex chars)
            import re
            return bool(re.match(r'^0x[a-fA-F0-9]{40}$', address))
        else:
            return True  # For other assets, accept any format