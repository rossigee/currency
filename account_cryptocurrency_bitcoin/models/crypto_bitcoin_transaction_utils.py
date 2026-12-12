import logging
import struct

from odoo import api, models
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


class CryptoBitcoinTransactionUtils(models.AbstractModel):
    _name = "crypto.bitcoin.transaction.utils"
    _description = "Bitcoin Transaction Parsing Utilities"

    @api.model
    def parse_transaction_hex(self, tx_hex, target_address=None):
        """
        Parse raw Bitcoin transaction hex to extract transaction data

        Args:
            tx_hex (str): Raw transaction in hex format
            target_address (str, optional): Address to calculate value for

        Returns:
            dict: Parsed transaction data with inputs, outputs, and calculated values
        """
        try:
            _logger.info(
                f"Parsing Bitcoin transaction hex, length: {len(tx_hex)} chars"
            )
            if target_address:
                _logger.info(f"Calculating value for target address: {target_address}")
            tx_bytes = bytes.fromhex(tx_hex)
            if len(tx_bytes) < 10:
                raise ValidationError(self.env._("Transaction too short")) from None
            version = struct.unpack("<I", tx_bytes[:4])[0]
            offset = 4
            is_segwit = False
            if (
                offset + 2 < len(tx_bytes)
                and tx_bytes[offset] == 0
                and (tx_bytes[offset + 1] == 1)
            ):
                is_segwit = True
                offset += 2
                _logger.info(f"SegWit transaction detected, version: {version}")
            else:
                _logger.info(f"Legacy transaction, version: {version}")
            inputs, offset = self._parse_transaction_inputs(tx_bytes, offset)
            outputs, offset = self._parse_transaction_outputs(
                tx_bytes, offset, target_address
            )
            if is_segwit:
                offset = self._skip_witness_data(tx_bytes, offset, len(inputs))
            target_value = 0
            if target_address:
                received = 0
                for output in outputs:
                    if output.get("address") == target_address:
                        received += output["value"]
                        _logger.info(f"✓ RECEIVED: {output['value']} sats in output")
                sent = 0
                for _input_data in inputs:
                    pass
                target_value = received - sent
                _logger.info(
                    f"Net effect for {target_address}: +{received} sats received, -{sent} sats sent, net: {target_value} sats"
                )
            _logger.info(
                f"Parsed transaction: {len(inputs)} inputs, {len(outputs)} outputs"
            )
            if target_address:
                _logger.info(
                    f"Total value for {target_address}: {target_value} satoshis"
                )
            self._validate_transaction_amounts(target_value, outputs, target_address)
            return {
                "version": version,
                "is_segwit": is_segwit,
                "inputs": inputs,
                "outputs": outputs,
                "target_value": target_value,
                "fee": 0,
            }
        except Exception as e:
            _logger.error(f"Failed to parse transaction hex: {e!s}")
            raise ValidationError(
                self.env._("Transaction parsing failed: insufficient data for outputs")
            ) from None

    def _parse_transaction_inputs(self, tx_bytes, offset):
        """Parse transaction inputs"""
        input_count, offset = self._parse_varint(tx_bytes, offset)
        _logger.debug(f"Input count: {input_count}")
        inputs = []
        for i in range(input_count):
            if offset + 36 > len(tx_bytes):
                _logger.warning(f"Transaction too short for input {i}")
                break
            prev_hash = tx_bytes[offset : offset + 32].hex()
            prev_index = struct.unpack("<I", tx_bytes[offset + 32 : offset + 36])[0]
            offset += 36
            script_len, offset = self._parse_varint(tx_bytes, offset)
            if offset + script_len > len(tx_bytes):
                _logger.warning(f"Transaction too short for input {i} script")
                break
            script = tx_bytes[offset : offset + script_len].hex()
            offset += script_len
            if offset + 4 > len(tx_bytes):
                _logger.warning(f"Transaction too short for input {i} sequence")
                break
            sequence = struct.unpack("<I", tx_bytes[offset : offset + 4])[0]
            offset += 4
            inputs.append(
                {
                    "prev_hash": prev_hash,
                    "prev_index": prev_index,
                    "script": script,
                    "sequence": sequence,
                }
            )
        return (inputs, offset)

    def _parse_transaction_outputs(self, tx_bytes, offset, target_address=None):
        """Parse transaction outputs"""
        if offset >= len(tx_bytes):
            raise ValidationError(
                self.env._("Transaction parsing failed: insufficient data for outputs")
            ) from None
        output_count, offset = self._parse_varint(tx_bytes, offset)
        _logger.debug(f"Output count: {output_count}")
        outputs = []
        for i in range(output_count):
            if offset + 8 > len(tx_bytes):
                _logger.warning(f"Transaction too short for output {i} value")
                break
            value = struct.unpack("<Q", tx_bytes[offset : offset + 8])[0]
            offset += 8
            script_len, offset = self._parse_varint(tx_bytes, offset)
            if offset + script_len > len(tx_bytes):
                _logger.warning(f"Transaction too short for output {i} script")
                break
            script = tx_bytes[offset : offset + script_len]
            script_hex = script.hex()
            offset += script_len
            try:
                output_address = self._script_to_address(script_hex)
                if target_address and output_address:
                    if output_address == target_address:
                        _logger.info(
                            f"✓ MATCH: Output {i}: {value} sats → {output_address}"
                        )
                    else:
                        _logger.debug(f"Output {i}: {value} sats → {output_address}")
            except Exception as addr_err:
                _logger.warning(f"Could not parse address for output {i}: {addr_err!s}")
                output_address = f"UNPARSEABLE:{script_hex[:16]}"
            outputs.append(
                {"value": value, "script": script_hex, "address": output_address}
            )
        return (outputs, offset)

    def _skip_witness_data(self, tx_bytes, offset, input_count):
        """Skip witness data for SegWit transactions"""
        _logger.debug(f"Parsing witness data, offset: {offset}")
        try:
            for i in range(input_count):
                if offset >= len(tx_bytes):
                    _logger.warning(f"Insufficient data for witness {i}")
                    break
                witness_count, offset = self._parse_varint(tx_bytes, offset)
                _logger.debug(f"Input {i} has {witness_count} witness stack items")
                for j in range(witness_count):
                    if offset >= len(tx_bytes):
                        break
                    witness_len, offset = self._parse_varint(tx_bytes, offset)
                    if offset + witness_len > len(tx_bytes):
                        _logger.warning(f"Witness item {j} too long")
                        break
                    offset += witness_len
        except Exception as witness_err:
            _logger.warning(f"Failed to parse witness data: {witness_err!s}")
        _logger.debug(f"Completed witness parsing, final offset: {offset}")
        return offset

    def _validate_transaction_amounts(self, target_value, outputs, target_address):
        """Validate that parsed transaction amounts are reasonable"""
        max_reasonable = 21000000 * 100000000
        for i, output in enumerate(outputs):
            if output["value"] > max_reasonable:
                _logger.error(
                    f"Invalid amount in output {i}: {output['value']} sats (>{21000000} BTC)"
                )
                raise ValidationError(
                    self.env._(
                        "Transaction parsing failed: insufficient data for outputs"
                    )
                ) from None
        if target_address and target_value == 0:
            has_output_to_address = any(
                output.get("address") == target_address for output in outputs
            )
            if not has_output_to_address:
                _logger.info(
                    f"Zero value transaction for {target_address} - likely a send transaction where address is in inputs"
                )

    def _script_to_address(self, script_hex):
        """Convert script pubkey to Bitcoin address"""
        return self.env["crypto.bip32.utils"]._script_to_address(script_hex)

    def _parse_varint(self, data, offset):
        """Parse Bitcoin variable integer"""
        if offset >= len(data):
            return (0, offset)
        first_byte = data[offset]
        if first_byte < 253:
            return (first_byte, offset + 1)
        elif first_byte == 253:
            if offset + 2 >= len(data):
                return (0, offset + 1)
            return (struct.unpack("<H", data[offset + 1 : offset + 3])[0], offset + 3)
        elif first_byte == 254:
            if offset + 4 >= len(data):
                return (0, offset + 1)
            return (struct.unpack("<I", data[offset + 1 : offset + 5])[0], offset + 5)
        else:
            if offset + 8 >= len(data):
                return (0, offset + 1)
            return (struct.unpack("<Q", data[offset + 1 : offset + 9])[0], offset + 9)
