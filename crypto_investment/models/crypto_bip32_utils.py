# -*- coding: utf-8 -*-
"""BIP32/BIP84/BIP49/BIP44/BIP86 helpers for XPUB derivation.

Implements public child key derivation (CKDpub) and Bitcoin address encoding
for single-sig descriptors. Private keys are never accepted or derived.
"""

from odoo import api, models
from odoo.exceptions import ValidationError

import base58
import hashlib
import hmac
import struct

# secp256k1 curve parameters
_P = 2 ** 256 - 2 ** 32 - 977
_N = 0xFFFFFFFF_FFFFFFFF_FFFFFFFF_FFFFFFFE_BAAEDCE6_AF48A03B_BFD25E8C_D0364141
_Gx = 0x79BE667E_F9DCBBAC_55A06295_CE870B07_029BFCDB_2DCE28D9_59F2815B_16F81798
_Gy = 0x483ADA77_26A3C465_5DA4FBFC_0E1108A8_FD17B448_A6855419_9C47D08F_FB10D4B8

# BIP32 version bytes
_XPUB_VERSIONS = {
    b'\x04\x88\xb2\x1e': {'name': 'xpub', 'network': 'mainnet', 'script': 'p2pkh'},
    b'\x04\x9d\x7c\xb2': {'name': 'ypub', 'network': 'mainnet', 'script': 'p2sh-p2wpkh'},
    b'\x02\x95\xb4\x3f': {'name': 'zpub', 'network': 'mainnet', 'script': 'p2wpkh'},
    b'\x04\xb2\x47\x46': {'name': 'Zpub', 'network': 'mainnet', 'script': 'p2wsh'},
    b'\x04\x88\xad\xe4': {'name': 'xprv', 'network': 'mainnet', 'script': 'p2pkh', 'private': True},
    b'\x04\x35\x87\xcf': {'name': 'tprv', 'network': 'testnet', 'script': 'p2pkh', 'private': True},
    b'\x04\x35\x83\x94': {'name': 'tpub', 'network': 'testnet', 'script': 'p2pkh'},
    b'\x04\x4a\x52\x62': {'name': 'upub', 'network': 'testnet', 'script': 'p2sh-p2wpkh'},
    b'\x02\x57\x50\x48': {'name': 'vpub', 'network': 'testnet', 'script': 'p2wpkh'},
}


def _inv_mod(a, n):
    return pow(a % n, n - 2, n)


def _is_on_curve(x, y):
    return (y * y - x * x * x - 7) % _P == 0


def _point_add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and y1 != y2:
        return None
    if x1 == x2:
        m = (3 * x1 * x1 * _inv_mod(2 * y1, _P)) % _P
    else:
        m = ((y2 - y1) * _inv_mod(x2 - x1, _P)) % _P
    x3 = (m * m - x1 - x2) % _P
    y3 = (m * (x1 - x3) - y1) % _P
    return x3, y3


def _point_mul(k, point):
    result = None
    addend = point
    while k:
        if k & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        k >>= 1
    return result


G = (_Gx, _Gy)


def _compress_point(x, y):
    prefix = b'\x02' if y % 2 == 0 else b'\x03'
    return prefix + x.to_bytes(32, 'big')


def _decompress_pubkey(data):
    if len(data) != 33 or data[0] not in (2, 3):
        raise ValidationError('Invalid compressed public key')
    x = int.from_bytes(data[1:], 'big')
    rhs = (x * x * x + 7) % _P
    y = pow(rhs, (_P + 1) // 4, _P)
    if (y * y - rhs) % _P != 0:
        raise ValidationError('Invalid public key point')
    if (y % 2 == 0) != (data[0] == 2):
        y = _P - y
    if not _is_on_curve(x, y):
        raise ValidationError('Invalid public key point')
    return x, y


def _hash160(data):
    return hashlib.new('ripemd160', hashlib.sha256(data).digest()).digest()


def _bech32_polymod(values):
    gen = [0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3]
    chk = 1
    for v in values:
        b = chk >> 25
        chk = ((chk & 0x1ffffff) << 5) ^ v
        for i in range(5):
            chk ^= gen[i] if ((b >> i) & 1) else 0
    return chk


def _bech32_hrp_expand(hrp):
    return [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]


def _bech32_create_checksum(hrp, data, spec):
    const = 0x2bc830a3 if spec == 'bech32m' else 1
    values = _bech32_hrp_expand(hrp) + data
    polymod = _bech32_polymod(values + [0, 0, 0, 0, 0, 0]) ^ const
    return [(polymod >> 5 * (5 - i)) & 31 for i in range(6)]


def _convertbits(data, frombits, tobits, pad=True):
    acc = 0
    bits = 0
    ret = []
    maxv = (1 << tobits) - 1
    for value in data:
        if value < 0 or (value >> frombits):
            return None
        acc = (acc << frombits) | value
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            ret.append((acc >> bits) & maxv)
    if pad:
        if bits:
            ret.append((acc << (tobits - bits)) & maxv)
    elif bits >= frombits or ((acc << (tobits - bits)) & maxv):
        return None
    return ret


_BECH32_CHARSET = 'qpzry9x8gf2tvdw0s3jn54khce6mua7l'


def _bech32_encode(hrp, witver, witprog):
    spec = 'bech32m' if witver > 0 else 'bech32'
    data = [witver] + _convertbits(list(witprog), 8, 5)
    checksum = _bech32_create_checksum(hrp, data, spec)
    return hrp + '1' + ''.join(_BECH32_CHARSET[d] for d in data + checksum)


class CryptoBip32Utils(models.AbstractModel):
    # Extend the shared BIP32 model shipped by account_cryptocurrency_bitcoin
    # instead of redefining it (two modules declaring the same _name silently
    # shadow each other in the registry).
    _inherit = 'crypto.bip32.utils'

    @api.model
    def _parse_xpub(self, xpub):
        try:
            decoded = base58.b58decode_check(xpub)
        except Exception as exc:
            raise ValidationError('Invalid XPUB encoding: %s' % exc)
        if len(decoded) != 78:
            raise ValidationError('Invalid XPUB length')
        version = decoded[:4]
        info = _XPUB_VERSIONS.get(version)
        if not info:
            raise ValidationError('Unsupported XPUB version')
        if info.get('private'):
            raise ValidationError('Private extended keys are not allowed')
        return {
            'version': version,
            'depth': decoded[4],
            'parent_fingerprint': decoded[5:9],
            'child_number': struct.unpack('>I', decoded[9:13])[0],
            'chain_code': decoded[13:45],
            'pubkey': decoded[45:78],
            'info': info,
        }

    @api.model
    def validate_xpub_format(self, xpub, asset_type='btc'):
        if not xpub or not isinstance(xpub, str):
            return False
        try:
            parsed = self._parse_xpub(xpub.strip())
            _decompress_pubkey(parsed['pubkey'])
            return True
        except Exception:
            return False

    @api.model
    def _ckd_pub(self, parent_pubkey, chain_code, index):
        if index >= 0x80000000:
            raise ValidationError('Hardened derivation is not possible from an XPUB')
        data = parent_pubkey + struct.pack('>I', index)
        h = hmac.new(chain_code, data, hashlib.sha512).digest()
        il, ir = h[:32], h[32:]
        il_int = int.from_bytes(il, 'big')
        if il_int >= _N:
            raise ValidationError('Invalid child key derivation (IL >= n)')
        parent_point = _decompress_pubkey(parent_pubkey)
        child_point = _point_add(_point_mul(il_int, G), parent_point)
        if child_point is None:
            raise ValidationError('Invalid child key derivation (point at infinity)')
        return _compress_point(*child_point), ir

    @api.model
    def _derive_pubkey(self, xpub, path_indexes):
        parsed = self._parse_xpub(xpub)
        pubkey = parsed['pubkey']
        chain_code = parsed['chain_code']
        for index in path_indexes:
            pubkey, chain_code = self._ckd_pub(pubkey, chain_code, index)
        return pubkey

    @api.model
    def _script_type_for_purpose(self, derivation_path, version):
        path = (derivation_path or '').replace('h', "'")
        if "84'" in path:
            return 'p2wpkh'
        if "49'" in path:
            return 'p2sh-p2wpkh'
        if "44'" in path:
            return 'p2pkh'
        if "86'" in path:
            return 'p2tr'
        info = _XPUB_VERSIONS.get(version, {})
        return info.get('script', 'p2wpkh')

    @api.model
    def _encode_address(self, pubkey, script_type, network='mainnet'):
        if script_type == 'p2pkh':
            prefix = b'\x00' if network == 'mainnet' else b'\x6f'
            encoded = base58.b58encode_check(prefix + _hash160(pubkey))
            return encoded.decode() if isinstance(encoded, bytes) else encoded
        if script_type == 'p2sh-p2wpkh':
            witness_program = b'\x00\x14' + _hash160(pubkey)
            prefix = b'\x05' if network == 'mainnet' else b'\xc4'
            encoded = base58.b58encode_check(prefix + _hash160(witness_program))
            return encoded.decode() if isinstance(encoded, bytes) else encoded
        if script_type == 'p2wpkh':
            hrp = 'bc' if network == 'mainnet' else 'tb'
            return _bech32_encode(hrp, 0, _hash160(pubkey))
        if script_type == 'p2tr':
            # BIP86/Taproot requires bech32m and x-only key/taproot tweak; fail closed
            # until implementation is complete and Core-validated (decision 6).
            raise ValidationError('Taproot/BIP86 (p2tr) derivation is not supported; fail closed until Core-validated implementation is available')
        raise ValidationError('Unsupported script type: %s' % script_type)

    @api.model
    def derive_address_from_xpub(self, xpub, change, index, base_path="m", address_type="bech32"):
        if index < 0 or index >= 0x80000000:
            raise ValidationError('Invalid address index')
        if change not in (0, 1, '0', '1'):
            raise ValidationError('Invalid change value')
        change = int(change)
        parsed = self._parse_xpub(xpub)
        pubkey = self._derive_pubkey(xpub, [change, index])
        network = parsed['info'].get('network', 'mainnet')
        script_map = {
            'bech32': 'p2wpkh',
            'p2wpkh': 'p2wpkh',
            'p2pkh': 'p2pkh',
            'p2sh': 'p2sh-p2wpkh',
            'p2sh-p2wpkh': 'p2sh-p2wpkh',
            'taproot': 'p2tr',
            'p2tr': 'p2tr',
        }
        script_type = script_map.get((address_type or '').lower())
        if not script_type:
            raise ValidationError('Unsupported address type: %s' % address_type)
        address = self._encode_address(pubkey, script_type, network=network)
        return {
            'index': index,
            'change': change,
            'path': f"{base_path}/{change}/{index}",
            'address': address,
            'address_type': script_type,
            'public_key': pubkey.hex(),
            'derivation_success': True,
        }

    @api.model
    def derive_addresses_batch(self, xpub, start_index=0, count=20, change=False, address_type="bech32"):
        addresses = []
        change_int = 1 if change else 0
        for i in range(start_index, start_index + count):
            addr_info = self.derive_address_from_xpub(
                xpub, change_int, i,
                base_path="m",
                address_type=address_type,
            )
            addresses.append(addr_info)
        return addresses

    @api.model
    def _witness_script_sortedmulti(self, m_threshold, pubkeys):
        # BIP67 sortedmulti: sort pubkeys lexicographically
        pubkeys_sorted = sorted(pubkeys)
        script = bytes([80 + m_threshold])  # OP_m
        for pk in pubkeys_sorted:
            script += bytes([len(pk)]) + pk
        script += bytes([80 + len(pubkeys_sorted)])  # OP_n
        script += b'\xae'  # OP_CHECKMULTISIG
        return script

    @api.model
    def generate_multisig_address(self, xpubs_with_paths, m_threshold, script_type, change=0, index=0):
        if m_threshold < 1 or m_threshold > len(xpubs_with_paths):
            raise ValidationError('Invalid multisig threshold')
        if change not in (0, 1, '0', '1'):
            raise ValidationError('Invalid change value')
        change = int(change)
        pubkeys = []
        for item in xpubs_with_paths:
            if isinstance(item, (list, tuple)):
                xpub, _path = item[0], (item[1] if len(item) > 1 else 'm')
            else:
                xpub = item
            parsed = self._parse_xpub(xpub)
            pubkey = self._derive_pubkey(xpub, [change, index])
            pubkeys.append(pubkey)
        witness_script = self._witness_script_sortedmulti(m_threshold, pubkeys)
        script_hash = hashlib.sha256(witness_script).digest()
        if script_type in ('p2wsh', 'bech32'):
            address = _bech32_encode('bc', 0, script_hash)
        elif script_type in ('p2sh-p2wsh', 'p2sh_p2wsh'):
            witness_program = b'\x00\x20' + script_hash
            address = base58.b58encode_check(b'\x05' + _hash160(witness_program))
            address = address.decode() if isinstance(address, bytes) else address
        elif script_type == 'p2sh':
            # Legacy P2SH multisig (redeem script hash160)
            legacy_script = self._legacy_script_sortedmulti(m_threshold, pubkeys)
            address = base58.b58encode_check(b'\x05' + _hash160(legacy_script))
            address = address.decode() if isinstance(address, bytes) else address
        else:
            raise ValidationError('Unsupported multisig script type: %s' % script_type)
        return {
            'address': address,
            'script_type': script_type,
            'threshold': m_threshold,
            'total_cosigners': len(xpubs_with_paths),
            'derivation_success': True,
            'change': change,
            'index': index,
        }

    @api.model
    def _legacy_script_sortedmulti(self, m_threshold, pubkeys):
        pubkeys_sorted = sorted(pubkeys)
        script = bytes([80 + m_threshold])
        for pk in pubkeys_sorted:
            script += bytes([len(pk)]) + pk
        script += bytes([80 + len(pubkeys_sorted)])
        script += b'\xae'
        return script

    @api.model
    def get_derivation_path_info(self, derivation_path):
        if not derivation_path:
            return {'purpose': 44, 'coin': 0, 'account': 0, 'is_standard': False}
        try:
            parts = derivation_path.replace("m/", "").replace("'", "h").split("/")
            purpose = int(parts[0].replace("h", ""))
            coin = int(parts[1].replace("h", "")) if len(parts) > 1 else 0
            account = int(parts[2].replace("h", "")) if len(parts) > 2 else 0
            return {
                'purpose': purpose,
                'coin': coin,
                'account': account,
                'is_standard': purpose in [44, 45, 48, 49, 84, 86],
            }
        except Exception:
            return {'purpose': 44, 'coin': 0, 'account': 0, 'is_standard': False}
