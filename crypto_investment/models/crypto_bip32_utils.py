"""BIP32/BIP84/BIP49/BIP44/BIP86 helpers for XPUB derivation.

Implements public child key derivation (CKDpub) and Bitcoin address encoding
for single-sig descriptors. Private keys are never accepted or derived.
"""

import hashlib
import hmac
import struct

import base58

from odoo import _, api, models
from odoo.exceptions import ValidationError

_P = 2**256 - 2**32 - 977
_N = 115792089237316195423570985008687907852837564279074904382605163141518161494337
_Gx = 55066263022277343669578718895168534326250603453777594175500187360389116729240
_Gy = 32670510020758816978083085130507043184471273380659243275938904335757337482424
_XPUB_VERSIONS = {
    b"\x04\x88\xb2\x1e": {"name": "xpub", "network": "mainnet", "script": "p2pkh"},
    b"\x04\x9d|\xb2": {"name": "ypub", "network": "mainnet", "script": "p2sh-p2wpkh"},
    b"\x02\x95\xb4?": {"name": "zpub", "network": "mainnet", "script": "p2wpkh"},
    b"\x04\xb2GF": {"name": "Zpub", "network": "mainnet", "script": "p2wsh"},
    b"\x04\x88\xad\xe4": {
        "name": "xprv",
        "network": "mainnet",
        "script": "p2pkh",
        "private": True,
    },
    b"\x045\x87\xcf": {
        "name": "tprv",
        "network": "testnet",
        "script": "p2pkh",
        "private": True,
    },
    b"\x045\x83\x94": {"name": "tpub", "network": "testnet", "script": "p2pkh"},
    b"\x04JRb": {"name": "upub", "network": "testnet", "script": "p2sh-p2wpkh"},
    b"\x02WPH": {"name": "vpub", "network": "testnet", "script": "p2wpkh"},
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
        m = 3 * x1 * x1 * _inv_mod(2 * y1, _P) % _P
    else:
        m = (y2 - y1) * _inv_mod(x2 - x1, _P) % _P
    x3 = (m * m - x1 - x2) % _P
    y3 = (m * (x1 - x3) - y1) % _P
    return (x3, y3)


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
    prefix = b"\x02" if y % 2 == 0 else b"\x03"
    return prefix + x.to_bytes(32, "big")


def _decompress_pubkey(data):
    # Module-level helper: no env/registry; lazy translation via odoo._.
    if len(data) != 33 or data[0] not in (2, 3):
        raise ValidationError(_("Invalid compressed public key"))  # pylint: disable=prefer-env-translation
    x = int.from_bytes(data[1:], "big")
    rhs = (x * x * x + 7) % _P
    y = pow(rhs, (_P + 1) // 4, _P)
    if (y * y - rhs) % _P != 0:
        raise ValidationError(_("Invalid public key point"))  # pylint: disable=prefer-env-translation
    if (y % 2 == 0) != (data[0] == 2):
        y = _P - y
    if not _is_on_curve(x, y):
        raise ValidationError(_("Invalid public key point"))  # pylint: disable=prefer-env-translation
    return (x, y)


def _ripemd160_pure(data):
    """Pure-Python RIPEMD-160 fallback for OpenSSL 3 builds without legacy provider."""
    s = [
        [
            11,
            14,
            15,
            12,
            5,
            8,
            7,
            9,
            11,
            13,
            14,
            15,
            6,
            7,
            9,
            8,
            7,
            6,
            8,
            13,
            11,
            9,
            7,
            15,
            7,
            12,
            15,
            9,
            11,
            7,
            13,
            12,
            11,
            13,
            6,
            7,
            14,
            9,
            13,
            15,
            14,
            8,
            13,
            6,
            5,
            12,
            7,
            5,
            11,
            12,
            14,
            15,
            14,
            15,
            9,
            8,
            9,
            14,
            5,
            6,
            8,
            6,
            5,
            12,
            9,
            15,
            5,
            11,
            6,
            8,
            13,
            12,
            5,
            12,
            13,
            14,
            11,
            8,
            5,
            6,
        ],
        [
            8,
            9,
            9,
            11,
            13,
            15,
            15,
            5,
            7,
            7,
            8,
            11,
            14,
            14,
            12,
            6,
            9,
            13,
            15,
            7,
            12,
            8,
            9,
            11,
            7,
            7,
            12,
            7,
            6,
            15,
            13,
            11,
            9,
            7,
            15,
            11,
            8,
            6,
            6,
            14,
            12,
            13,
            5,
            14,
            13,
            13,
            7,
            5,
            15,
            5,
            8,
            11,
            14,
            14,
            6,
            14,
            6,
            9,
            12,
            9,
            12,
            5,
            15,
            8,
            8,
            5,
            12,
            9,
            12,
            5,
            14,
            6,
            8,
            13,
            6,
            5,
            15,
            13,
            11,
            11,
        ],
    ]
    r = [
        [
            0,
            1,
            2,
            3,
            4,
            5,
            6,
            7,
            8,
            9,
            10,
            11,
            12,
            13,
            14,
            15,
            7,
            4,
            13,
            1,
            10,
            6,
            15,
            3,
            12,
            0,
            9,
            5,
            2,
            14,
            11,
            8,
            3,
            10,
            14,
            4,
            9,
            15,
            8,
            1,
            2,
            7,
            0,
            6,
            13,
            11,
            5,
            12,
            1,
            9,
            11,
            10,
            0,
            8,
            12,
            4,
            13,
            3,
            7,
            15,
            14,
            5,
            6,
            2,
            4,
            0,
            5,
            9,
            7,
            12,
            2,
            10,
            14,
            1,
            3,
            8,
            11,
            6,
            15,
            13,
        ],
        [
            5,
            14,
            7,
            0,
            9,
            2,
            11,
            4,
            13,
            6,
            15,
            8,
            1,
            10,
            3,
            12,
            6,
            11,
            3,
            7,
            0,
            13,
            5,
            10,
            14,
            15,
            8,
            12,
            4,
            9,
            1,
            2,
            15,
            5,
            1,
            3,
            7,
            14,
            6,
            9,
            11,
            8,
            12,
            2,
            10,
            0,
            4,
            13,
            8,
            6,
            4,
            1,
            3,
            11,
            15,
            0,
            5,
            12,
            2,
            13,
            9,
            7,
            10,
            14,
            12,
            15,
            10,
            4,
            1,
            5,
            8,
            7,
            6,
            2,
            13,
            14,
            0,
            3,
            9,
            11,
        ],
    ]
    k = [
        [0] * 16
        + [1518500249] * 16
        + [1859775393] * 16
        + [2400959708] * 16
        + [2840853838] * 16,
        [1352829926] * 16
        + [1548603684] * 16
        + [1836072691] * 16
        + [2053994217] * 16
        + [0] * 16,
    ]

    def rol(x, n):
        return (x << n | x >> 32 - n) & 4294967295

    def f(j, x, y, z):
        if j < 16:
            return x ^ y ^ z
        if j < 32:
            return x & y | ~x & z
        if j < 48:
            return (x | ~y) ^ z
        if j < 64:
            return x & z | y & ~z
        return x ^ (y | ~z)

    msg = bytearray(data)
    bit_len = len(msg) * 8 & 18446744073709551615
    msg.append(128)
    while len(msg) % 64 != 56:
        msg.append(0)
    msg += bit_len.to_bytes(8, "little")
    h0, h1, h2, h3, h4 = (1732584193, 4023233417, 2562383102, 271733878, 3285377520)
    for off in range(0, len(msg), 64):
        block = msg[off : off + 64]
        x = [int.from_bytes(block[i : i + 4], "little") for i in range(0, 64, 4)]
        al, bl, cl, dl, el = (h0, h1, h2, h3, h4)
        ar, br, cr, dr, er = (h0, h1, h2, h3, h4)
        for j in range(80):
            tl = al + f(j, bl, cl, dl) + x[r[0][j]] + k[0][j] & 4294967295
            tl = rol(tl, s[0][j]) + el & 4294967295
            al, el, dl, cl, bl = (el, dl, rol(cl, 10), bl, tl)
            jr = j
            tr = ar + f(79 - jr, br, cr, dr) + x[r[1][j]] + k[1][j] & 4294967295
            tr = rol(tr, s[1][j]) + er & 4294967295
            ar, er, dr, cr, br = (er, dr, rol(cr, 10), br, tr)
        t = h1 + cl + dr & 4294967295
        h1 = h2 + dl + er & 4294967295
        h2 = h3 + el + ar & 4294967295
        h3 = h4 + al + br & 4294967295
        h4 = h0 + bl + cr & 4294967295
        h0 = t
    return b"".join(h.to_bytes(4, "little") for h in (h0, h1, h2, h3, h4))


def _hash160(data):
    sha = hashlib.sha256(data).digest()
    try:
        return hashlib.new("ripemd160", sha).digest()
    except ValueError:
        try:
            from Crypto.Hash import RIPEMD160

            h = RIPEMD160.new()
            h.update(sha)
            return h.digest()
        except Exception:
            return _ripemd160_pure(sha)


def _bech32_polymod(values):
    gen = [996825010, 642813549, 513874426, 1027748829, 705979059]
    chk = 1
    for v in values:
        b = chk >> 25
        chk = (chk & 33554431) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if b >> i & 1 else 0
    return chk


def _bech32_hrp_expand(hrp):
    return [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]


def _bech32_create_checksum(hrp, data, spec):
    const = 734539939 if spec == "bech32m" else 1
    values = _bech32_hrp_expand(hrp) + data
    polymod = _bech32_polymod(values + [0, 0, 0, 0, 0, 0]) ^ const
    return [polymod >> 5 * (5 - i) & 31 for i in range(6)]


def _convertbits(data, frombits, tobits, pad=True):
    acc = 0
    bits = 0
    ret = []
    maxv = (1 << tobits) - 1
    for value in data:
        if value < 0 or value >> frombits:
            return None
        acc = acc << frombits | value
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            ret.append(acc >> bits & maxv)
    if pad:
        if bits:
            ret.append(acc << tobits - bits & maxv)
    elif bits >= frombits or acc << tobits - bits & maxv:
        return None
    return ret


_BECH32_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _bech32_encode(hrp, witver, witprog):
    spec = "bech32m" if witver > 0 else "bech32"
    data = [witver] + _convertbits(list(witprog), 8, 5)
    checksum = _bech32_create_checksum(hrp, data, spec)
    return hrp + "1" + "".join(_BECH32_CHARSET[d] for d in data + checksum)


class CryptoBip32Utils(models.AbstractModel):
    _name = "crypto.investment.bip32.utils"
    _description = "BIP32 Utility Functions for Crypto Assets"

    @api.model
    def _parse_xpub(self, xpub):
        try:
            decoded = base58.b58decode_check(xpub)
        except Exception as exc:
            raise ValidationError(self.env._("Invalid XPUB encoding: %s", exc))
        if len(decoded) != 78:
            raise ValidationError(self.env._("Invalid XPUB length"))
        version = decoded[:4]
        info = _XPUB_VERSIONS.get(version)
        if not info:
            raise ValidationError(self.env._("Unsupported XPUB version"))
        if info.get("private"):
            raise ValidationError(self.env._("Private extended keys are not allowed"))
        return {
            "version": version,
            "depth": decoded[4],
            "parent_fingerprint": decoded[5:9],
            "child_number": struct.unpack(">I", decoded[9:13])[0],
            "chain_code": decoded[13:45],
            "pubkey": decoded[45:78],
            "info": info,
        }

    @api.model
    def validate_xpub_format(self, xpub, asset_type="btc"):
        if not xpub or not isinstance(xpub, str):
            return False
        try:
            parsed = self._parse_xpub(xpub.strip())
            _decompress_pubkey(parsed["pubkey"])
            return True
        except Exception:
            return False

    @api.model
    def _ckd_pub(self, parent_pubkey, chain_code, index):
        if index >= 2147483648:
            raise ValidationError(
                self.env._("Hardened derivation is not possible from an XPUB")
            )
        data = parent_pubkey + struct.pack(">I", index)
        h = hmac.new(chain_code, data, hashlib.sha512).digest()
        il, ir = (h[:32], h[32:])
        il_int = int.from_bytes(il, "big")
        if il_int >= _N:
            raise ValidationError(self.env._("Invalid child key derivation (IL >= n)"))
        parent_point = _decompress_pubkey(parent_pubkey)
        child_point = _point_add(_point_mul(il_int, G), parent_point)
        if child_point is None:
            raise ValidationError(
                self.env._("Invalid child key derivation (point at infinity)")
            )
        return (_compress_point(*child_point), ir)

    @api.model
    def _derive_pubkey(self, xpub, path_indexes):
        parsed = self._parse_xpub(xpub)
        pubkey = parsed["pubkey"]
        chain_code = parsed["chain_code"]
        for index in path_indexes:
            pubkey, chain_code = self._ckd_pub(pubkey, chain_code, index)
        return pubkey

    @api.model
    def _script_type_for_purpose(self, derivation_path, version):
        path = (derivation_path or "").replace("h", "'")
        if "84'" in path:
            return "p2wpkh"
        if "49'" in path:
            return "p2sh-p2wpkh"
        if "44'" in path:
            return "p2pkh"
        if "86'" in path:
            return "p2tr"
        info = _XPUB_VERSIONS.get(version, {})
        return info.get("script", "p2wpkh")

    @api.model
    def _encode_address(self, pubkey, script_type, network="mainnet"):
        if script_type == "p2pkh":
            prefix = b"\x00" if network == "mainnet" else b"o"
            encoded = base58.b58encode_check(prefix + _hash160(pubkey))
            return encoded.decode() if isinstance(encoded, bytes) else encoded
        if script_type == "p2sh-p2wpkh":
            witness_program = b"\x00\x14" + _hash160(pubkey)
            prefix = b"\x05" if network == "mainnet" else b"\xc4"
            encoded = base58.b58encode_check(prefix + _hash160(witness_program))
            return encoded.decode() if isinstance(encoded, bytes) else encoded
        if script_type == "p2wpkh":
            hrp = "bc" if network == "mainnet" else "tb"
            return _bech32_encode(hrp, 0, _hash160(pubkey))
        if script_type == "p2tr":
            raise ValidationError(
                self.env._(
                    "Taproot/BIP86 (p2tr) derivation is not supported; fail closed until Core-validated implementation is available"
                )
            )
        raise ValidationError(self.env._("Unsupported script type: %s", script_type))

    @api.model
    def derive_address_from_xpub(
        self, xpub, change, index, base_path="m", address_type="bech32"
    ):
        if index < 0 or index >= 2147483648:
            raise ValidationError(self.env._("Invalid address index"))
        if change not in (0, 1, "0", "1"):
            raise ValidationError(self.env._("Invalid change value"))
        change = int(change)
        parsed = self._parse_xpub(xpub)
        pubkey = self._derive_pubkey(xpub, [change, index])
        network = parsed["info"].get("network", "mainnet")
        script_map = {
            "bech32": "p2wpkh",
            "p2wpkh": "p2wpkh",
            "p2pkh": "p2pkh",
            "p2sh": "p2sh-p2wpkh",
            "p2sh-p2wpkh": "p2sh-p2wpkh",
            "taproot": "p2tr",
            "p2tr": "p2tr",
        }
        script_type = script_map.get((address_type or "").lower())
        if not script_type:
            raise ValidationError(
                self.env._("Unsupported address type: %s", address_type)
            )
        address = self._encode_address(pubkey, script_type, network=network)
        return {
            "index": index,
            "change": change,
            "path": f"{base_path}/{change}/{index}",
            "address": address,
            "address_type": script_type,
            "public_key": pubkey.hex(),
            "derivation_success": True,
        }

    @api.model
    def derive_addresses_batch(
        self, xpub, start_index=0, count=20, change=False, address_type="bech32"
    ):
        addresses = []
        change_int = 1 if change else 0
        for i in range(start_index, start_index + count):
            addr_info = self.derive_address_from_xpub(
                xpub, change_int, i, base_path="m", address_type=address_type
            )
            addresses.append(addr_info)
        return addresses

    @api.model
    def _witness_script_sortedmulti(self, m_threshold, pubkeys):
        pubkeys_sorted = sorted(pubkeys)
        script = bytes([80 + m_threshold])
        for pk in pubkeys_sorted:
            script += bytes([len(pk)]) + pk
        script += bytes([80 + len(pubkeys_sorted)])
        script += b"\xae"
        return script

    @api.model
    def generate_multisig_address(
        self, xpubs_with_paths, m_threshold, script_type, change=0, index=0
    ):
        if m_threshold < 1 or m_threshold > len(xpubs_with_paths):
            raise ValidationError(self.env._("Invalid multisig threshold"))
        if change not in (0, 1, "0", "1"):
            raise ValidationError(self.env._("Invalid change value"))
        change = int(change)
        pubkeys = []
        for item in xpubs_with_paths:
            if isinstance(item, (list, tuple)):
                xpub, _path = (item[0], item[1] if len(item) > 1 else "m")
            else:
                xpub = item
            parsed = self._parse_xpub(xpub)
            pubkey = self._derive_pubkey(xpub, [change, index])
            pubkeys.append(pubkey)
        witness_script = self._witness_script_sortedmulti(m_threshold, pubkeys)
        script_hash = hashlib.sha256(witness_script).digest()
        if script_type in ("p2wsh", "bech32"):
            address = _bech32_encode("bc", 0, script_hash)
        elif script_type in ("p2sh-p2wsh", "p2sh_p2wsh"):
            witness_program = b"\x00 " + script_hash
            address = base58.b58encode_check(b"\x05" + _hash160(witness_program))
            address = address.decode() if isinstance(address, bytes) else address
        elif script_type == "p2sh":
            legacy_script = self._legacy_script_sortedmulti(m_threshold, pubkeys)
            address = base58.b58encode_check(b"\x05" + _hash160(legacy_script))
            address = address.decode() if isinstance(address, bytes) else address
        else:
            raise ValidationError(
                self.env._("Unsupported multisig script type: %s", script_type)
            )
        return {
            "address": address,
            "script_type": script_type,
            "threshold": m_threshold,
            "total_cosigners": len(xpubs_with_paths),
            "derivation_success": True,
            "change": change,
            "index": index,
        }

    @api.model
    def _legacy_script_sortedmulti(self, m_threshold, pubkeys):
        pubkeys_sorted = sorted(pubkeys)
        script = bytes([80 + m_threshold])
        for pk in pubkeys_sorted:
            script += bytes([len(pk)]) + pk
        script += bytes([80 + len(pubkeys_sorted)])
        script += b"\xae"
        return script

    @api.model
    def get_derivation_path_info(self, derivation_path):
        if not derivation_path:
            return {"purpose": 44, "coin": 0, "account": 0, "is_standard": False}
        try:
            parts = derivation_path.replace("m/", "").replace("'", "h").split("/")
            purpose = int(parts[0].replace("h", ""))
            coin = int(parts[1].replace("h", "")) if len(parts) > 1 else 0
            account = int(parts[2].replace("h", "")) if len(parts) > 2 else 0
            return {
                "purpose": purpose,
                "coin": coin,
                "account": account,
                "is_standard": purpose in [44, 45, 48, 49, 84, 86],
            }
        except Exception:
            return {"purpose": 44, "coin": 0, "account": 0, "is_standard": False}
