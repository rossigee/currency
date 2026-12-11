import json
import logging
import os
import socket
import ssl
import time

from odoo import api, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)


class ElectrumClient(models.AbstractModel):
    _name = "electrum.client"
    _description = "Electrum Server Client"

    @api.model
    def get_default_client(self):
        """Get configured Electrum client instance with failover support"""
        try:
            server_config = self.env["electrum.server.config"].get_best_server()
            return self
        except UserError:
            try:
                self.env["electrum.server.config"].create_default_servers()
                return self
            except Exception:
                raise ValidationError(
                    self.env._(
                        "No Electrum servers available. Please configure at least one Electrum server."
                    )
                ) from None

    @api.model
    def get_with_failover(self, network=None, max_attempts=3):
        """Get best available Electrum server configuration with failover"""
        try:
            servers = self.env["electrum.server.config"].get_active_servers(network)
            if not servers:
                self.env["electrum.server.config"].create_default_servers(
                    network or "mainnet"
                )
                servers = self.env["electrum.server.config"].get_active_servers(network)
            for attempt, server in enumerate(servers[:max_attempts]):
                try:
                    host, port, use_ssl = server._get_connection_settings()
                    result = self.test_connection(host, port, use_ssl)
                    if result["success"]:
                        _logger.info(f"Using Electrum server: {server.display_name}")
                        return server
                    else:
                        raise Exception(result.get("message", "Connection test failed"))
                except Exception as e:
                    _logger.warning(
                        f"Electrum server {server.name} failed (attempt {attempt + 1}): {e!s}"
                    )
                    if attempt == len(servers) - 1 or attempt == max_attempts - 1:
                        raise
                    continue
        except Exception as e:
            _logger.error(f"All Electrum servers failed: {e!s}")
            raise ValidationError(self.env._("No Electrum servers available: %s", e))

    @api.model
    def test_connection(self, host=None, port=None, use_ssl=None, timeout=None):
        """Test connection to Electrum server with configurable timeout"""
        try:
            if timeout is None:
                timeout = self._get_server_timeout(host, port) if host else 5
                timeout = min(timeout, 10)
            block_height = self._get_block_height_from_server(
                host, port, use_ssl, timeout
            )
            return {
                "success": True,
                "message": f"Connected successfully, block height: {block_height}",
                "block_height": block_height,
            }
        except Exception as e:
            return {
                "success": False,
                "message": f"Connection failed: {e!s}",
                "error": str(e),
            }

    @api.model
    def get_address_history(self, address, host=None, port=None, use_ssl=True):
        """
        Get transaction history for a Bitcoin address via Electrum protocol with failover  # noqa: E501

        Args:
            address (str): Bitcoin address
            host (str): Electrum server hostname (overrides server configs)
            port (int): Electrum server port (overrides server configs)
            use_ssl (bool): Use SSL connection (overrides server configs)

        Returns:
            list: Transaction history in standardized format
        """
        _logger.info(f"Fetching address history via Electrum for: {address}")
        script_hash = self.env["crypto.bip32.utils"].address_to_script_hash(address)
        _logger.info(f"Converted address to script hash: {script_hash}")
        if host and port is not None:
            return self._get_history_from_server(
                address, script_hash, host, port, use_ssl
            )
        try:
            servers = self.env["electrum.server.config"].get_failover_chain(
                network="mainnet"
            )
            if not servers:
                host, port, use_ssl = self._get_electrum_config(host, port, use_ssl)
                return self._get_history_from_server(
                    address, script_hash, host, port, use_ssl
                )
            last_error = None
            for attempt, server in enumerate(servers):
                try:
                    server_host, server_port, server_ssl = (
                        server._get_connection_settings()
                    )
                    _logger.info(
                        f"Trying Electrum server {attempt + 1}/{len(servers)}: {server.display_name}"
                    )
                    server_timeout = server.timeout_seconds
                    return self._get_history_from_server(
                        address,
                        script_hash,
                        server_host,
                        server_port,
                        server_ssl,
                        server_timeout,
                    )
                except Exception as e:
                    last_error = e
                    _logger.warning(f"Electrum server {server.name} failed: {e!s}")
                    continue
            raise ValidationError(
                self.env._("All Electrum servers failed. Last error: %s", last_error)
            )
        except Exception as e:
            _logger.error(f"Failed to get address history via Electrum: {e!s}")
            raise ValidationError(self.env._("Electrum address history failed: %s", e))

    def _get_history_from_server(
        self, address, script_hash, host, port, use_ssl, timeout=None
    ):
        """Get history from a specific Electrum server with configurable timeout and connection reuse"""
        sock = None
        try:
            sock = self._create_electrum_connection(host, port, use_ssl, timeout)
            connection = (host, port, use_ssl, sock, timeout)
            history = self._electrum_request_with_connection(
                sock, "blockchain.scripthash.get_history", [script_hash]
            )
            _logger.info(
                f"Electrum server {host}:{port} returned {len(history)} transactions"
            )
            current_height_response = self._electrum_request_with_connection(
                sock, "blockchain.headers.subscribe", []
            )
            current_height = (
                current_height_response.get("height", 0)
                if current_height_response
                else 0
            )
            _logger.info(f"Current blockchain height: {current_height}")
            transactions = []
            for item in history:
                txid = item["tx_hash"]
                height = item.get("height", 0)
                _logger.info(f"Raw Electrum history item for {txid}: {item}")
                if "value" in item:
                    electrum_value = item["value"]
                    _logger.info(
                        f"✓ Electrum provided direct value for {txid}: {electrum_value} sats (net effect)"
                    )
                    tx_data = {
                        "txid": txid,
                        "height": height,
                        "fee": 0,
                        "confirmations": max(0, current_height - height + 1)
                        if height > 0
                        else 0,
                        "value": electrum_value,
                        "vin": [],
                        "vout": [],
                        "block_time": None,
                    }
                    transactions.append(tx_data)
                    continue
                try:
                    tx_details = self._get_full_transaction_data(
                        txid, address, connection
                    )
                    confirmations = (
                        max(0, current_height - height + 1) if height > 0 else 0
                    )
                    block_time = None
                    if height > 0:
                        try:
                            _logger.info(
                                f"Fetching block header for height {height} to get timestamp"
                            )
                            block_header = self._electrum_request_with_connection(
                                sock, "blockchain.block.header", [height]
                            )
                            _logger.info(
                                f"Block header response for height {height}: {block_header}"
                            )
                            if block_header and isinstance(block_header, str):
                                block_time = self._parse_block_header_timestamp(
                                    block_header
                                )
                                if block_time:
                                    _logger.info(
                                        f"Successfully parsed block time for height {height}: {block_time}"
                                    )
                                else:
                                    _logger.error(
                                        f"Failed to parse timestamp from block header hex: {block_header}"
                                    )
                            elif block_header and "timestamp" in block_header:
                                block_time = block_header["timestamp"]
                                _logger.info(
                                    f"Successfully got block time for height {height}: {block_time}"
                                )
                            else:
                                _logger.error(
                                    f"Unexpected block header format for height {height}: {type(block_header)} - {block_header}"
                                )
                        except Exception as e:
                            _logger.error(
                                f"Failed to get block header for height {height}: {e!s}"
                            )
                            import traceback

                            _logger.error(f"Stack trace: {traceback.format_exc()}")
                    else:
                        _logger.info(
                            f"Transaction at height {height} is unconfirmed, no block time available"
                        )
                    tx_data = {
                        "txid": txid,
                        "height": height,
                        "fee": tx_details.get("fee", 0),
                        "confirmations": confirmations,
                        "value": tx_details.get("value", 0),
                        "vin": tx_details.get("vin", []),
                        "vout": tx_details.get("vout", []),
                        "block_time": block_time,
                        "block_hash": None,
                    }
                    _logger.info(
                        f"Prepared tx_data for {txid}: height={height}, block_time={block_time}, confirmations={confirmations}"
                    )
                    transactions.append(tx_data)
                except Exception as e:
                    _logger.error(
                        f"Failed to get full details for transaction {txid}: {e!s}"
                    )
                    raise ValidationError(
                        self.env._(
                            "Unable to fetch complete transaction data for %(arg0)s: %(arg1)s",
                            arg0=txid,
                            arg1=e,
                        )
                    )
            return transactions
        except Exception as e:
            _logger.error(f"Server {host}:{port} failed: {e!s}")
            raise
        finally:
            if sock:
                try:
                    sock.close()
                except Exception as exc:  # noqa: BLE001
                    _logger.debug("Electrum fallback failed: %s", exc, exc_info=True)

    def _get_full_transaction_data(self, txid, address, connection=None):
        """Get full transaction data including amounts for a specific address"""
        try:
            if connection:
                host, port, use_ssl, sock, timeout = connection
                try:
                    _logger.info(f"Attempting verbose transaction fetch for {txid}")
                    tx_verbose = self._electrum_request_with_connection(
                        sock, "blockchain.transaction.get", [txid, True]
                    )
                    _logger.info(
                        f"Verbose response type: {type(tx_verbose)}, content: {tx_verbose}"
                    )
                    if (
                        tx_verbose
                        and isinstance(tx_verbose, dict)
                        and ("vout" in tx_verbose)
                    ):
                        _logger.info(f"✓ Using verbose transaction data for {txid}")
                        return self._process_verbose_transaction(tx_verbose, address)
                    else:
                        _logger.warning(f"Verbose response not usable: {tx_verbose}")
                except Exception as e:
                    _logger.warning(
                        f"Verbose transaction fetch failed for {txid}, trying hex: {e!s}"
                    )
                _logger.info(f"Falling back to hex parsing for {txid}")
                tx_hex = self._electrum_request_with_connection(
                    sock, "blockchain.transaction.get", [txid]
                )
            else:
                servers = self.env["electrum.server.config"].get_failover_chain(
                    network="mainnet", max_servers=1
                )
                if servers:
                    server = servers[0]
                    host, port, use_ssl = server._get_connection_settings()
                    timeout = server.timeout_seconds
                else:
                    host, port, use_ssl = self._get_electrum_config()
                    timeout = 10
                tx_hex = self._electrum_request(
                    host, port, use_ssl, "blockchain.transaction.get", [txid], timeout
                )
            tx_utils = self.env["crypto.bitcoin.transaction.utils"]
            parsed_tx = tx_utils.parse_transaction_hex(tx_hex, address)
            tx_data = {
                "value": parsed_tx["target_value"],
                "vin": parsed_tx["inputs"],
                "vout": parsed_tx["outputs"],
                "fee": parsed_tx["fee"],
                "version": parsed_tx["version"],
            }
            return tx_data
        except Exception as e:
            _logger.error(f"Failed to get full transaction data for {txid}: {e!s}")
            raise

    def _script_to_address(self, script_hex):
        """Convert script pubkey to Bitcoin address"""
        return self.env["crypto.bip32.utils"]._script_to_address(script_hex)

    def _parse_block_header_timestamp(self, header_hex):
        """Parse timestamp from hex-encoded Bitcoin block header"""
        try:
            import struct

            header_bytes = bytes.fromhex(header_hex)
            if len(header_bytes) != 80:
                _logger.error(
                    f"Invalid block header length: {len(header_bytes)}, expected 80"
                )
                return None
            timestamp = struct.unpack("<I", header_bytes[68:72])[0]
            _logger.info(f"Parsed timestamp from block header: {timestamp}")
            return timestamp
        except Exception as e:
            _logger.error(f"Failed to parse block header timestamp: {e!s}")
            return None

    def _script_matches_address(self, script_hex, target_address):
        """Check if a script matches a target address by reverse-engineering the expected script"""
        try:
            if target_address.startswith("bc1q") and len(target_address) == 42:
                expected_script = self._address_to_script(target_address)
                matches = script_hex.lower() == expected_script.lower()
                if matches:
                    _logger.info(
                        f"✓ Script {script_hex} matches expected script for {target_address}"
                    )
                return matches
            return False
        except Exception as e:
            _logger.warning(f"Script matching failed: {e!s}")
            return False

    def _address_to_script(self, address):
        """Convert address back to expected script (reverse of _script_to_address)"""
        if address.startswith("bc1q") and len(address) == 42:
            try:
                script_hash = self.env["crypto.bip32.utils"].address_to_script_hash(
                    address
                )
                if len(address) == 42:
                    return f"0014{address[4:]}"
            except Exception as exc:  # noqa: BLE001
                _logger.debug("Bech32 script parse failed: %s", exc)
        return None

    def _process_verbose_transaction(self, tx_verbose, target_address):
        """Process verbose transaction data from Electrum server"""
        try:
            _logger.info(
                f"Processing verbose transaction data for address {target_address}"
            )
            received_value = 0
            sent_value = 0
            outputs = []
            inputs = []
            if "vout" in tx_verbose:
                for i, output in enumerate(tx_verbose["vout"]):
                    value = int(output.get("value", 0) * 100000000)
                    script_info = output.get("scriptPubKey", {})
                    addresses = script_info.get("addresses", [])
                    if target_address in addresses:
                        received_value += value
                        _logger.info(
                            f"✓ RECEIVED: Address {target_address} received {value} sats in output {i}"
                        )
                    outputs.append(
                        {
                            "value": value,
                            "addresses": addresses,
                            "type": script_info.get("type", "unknown"),
                        }
                    )
            if "vin" in tx_verbose:
                for i, input_data in enumerate(tx_verbose["vin"]):
                    input_value = input_data.get("value", 0)
                    input_addresses = input_data.get("addresses", [])
                    if target_address in input_addresses:
                        input_value_sats = (
                            int(input_value * 100000000)
                            if input_value < 1
                            else int(input_value)
                        )
                        sent_value += input_value_sats
                        _logger.info(
                            f"✓ SENT: Address {target_address} sent {input_value_sats} sats in input {i}"
                        )
                    inputs.append(
                        {
                            "txid": input_data.get("txid"),
                            "vout": input_data.get("vout"),
                            "value": input_value,
                            "addresses": input_addresses,
                        }
                    )
            net_value = received_value - sent_value
            _logger.info(
                f"Wallet impact for {target_address}: received {received_value} sats, sent {sent_value} sats, net: {net_value} sats"
            )
            fee = tx_verbose.get("fee", 0)
            if isinstance(fee, (int, float)):
                fee_sats = int(fee * 100000000) if fee < 1 else int(fee)
            else:
                fee_sats = 0
            _logger.info(
                f"Verbose transaction processed: net {net_value} sats for {target_address}, fee: {fee_sats} sats"
            )
            return {
                "value": net_value,
                "vin": inputs,
                "vout": outputs,
                "fee": fee_sats,
                "received": received_value,
                "sent": sent_value,
            }
        except Exception as e:
            _logger.error(f"Failed to process verbose transaction: {e!s}")
            raise

    @api.model
    def get_transaction(self, txid, host=None, port=None, use_ssl=True, timeout=None):
        """
        Get full transaction details by transaction ID

        Args:
            txid (str): Transaction ID
            host (str): Electrum server hostname
            port (int): Electrum server port
            use_ssl (bool): Use SSL connection
            timeout (int): Connection timeout in seconds

        Returns:
            dict: Full transaction data
        """
        try:
            _logger.info(f"Fetching transaction details via Electrum for: {txid}")
            host, port, use_ssl = self._get_electrum_config(host, port, use_ssl)
            tx_hex = self._electrum_request(
                host=host,
                port=port,
                use_ssl=use_ssl,
                method="blockchain.transaction.get",
                params=[txid],
                timeout=timeout,
            )
            return {"txid": txid, "hex": tx_hex, "parsed": False}
        except Exception as e:
            _logger.error(f"Failed to get transaction via Electrum: {e!s}")
            raise ValidationError(
                self.env._("Electrum transaction fetch failed: %s", e)
            )

    @api.model
    def get_block_height(self, host=None, port=None, use_ssl=True):
        """
        Get current blockchain height with failover support

        Returns:
            int: Current block height
        """
        if host and port is not None:
            return self._get_block_height_from_server(host, port, use_ssl)
        try:
            servers = self.env["electrum.server.config"].get_failover_chain(
                network="mainnet", max_servers=3
            )
            if not servers:
                host, port, use_ssl = self._get_electrum_config(host, port, use_ssl)
                return self._get_block_height_from_server(host, port, use_ssl)
            last_error = None
            for attempt, server in enumerate(servers):
                try:
                    server_host, server_port, server_ssl = (
                        server._get_connection_settings()
                    )
                    _logger.info(
                        f"Trying Electrum server {attempt + 1}/{len(servers)} for block height: {server.display_name}"
                    )
                    server_timeout = server.timeout_seconds
                    height = self._get_block_height_from_server(
                        server_host, server_port, server_ssl, server_timeout
                    )
                    if height > 0:
                        return height
                except Exception as e:
                    last_error = e
                    _logger.warning(
                        f"Electrum server {server.name} failed for block height: {e!s}"
                    )
                    continue
            _logger.error(
                f"All Electrum servers failed for block height. Last error: {last_error!s}"
            )
            return 0
        except Exception as e:
            _logger.error(f"Failed to get block height via Electrum: {e!s}")
            return 0

    def _get_block_height_from_server(self, host, port, use_ssl, timeout=None):
        """Get block height from a specific Electrum server with configurable timeout"""
        try:
            result = self._electrum_request(
                host=host,
                port=port,
                use_ssl=use_ssl,
                method="blockchain.headers.subscribe",
                params=[],
                timeout=timeout,
            )
            height = result.get("height", 0)
            _logger.info(
                f"Electrum server {host}:{port} returned block height: {height}"
            )
            return height
        except Exception as e:
            _logger.error(f"Server {host}:{port} failed for block height: {e!s}")
            raise

    def _electrum_request(self, host, port, use_ssl, method, params, timeout=None):
        """
        Make a request to Electrum server with configurable timeout

        Args:
            host (str): Server hostname
            port (int): Server port
            use_ssl (bool): Use SSL
            method (str): Electrum method name
            params (list): Method parameters
            timeout (int): Connection timeout in seconds (auto-detected if None)

        Returns:
            dict: Response data
        """
        if timeout is None:
            timeout = self._get_server_timeout(host, port)
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            if use_ssl:
                context = ssl.create_default_context()
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
                sock = context.wrap_socket(sock, server_hostname=host)
            _logger.info(
                f"Connecting to Electrum server: {host}:{port} (SSL: {use_ssl})"
            )
            sock.connect((host, port))
            request = {"id": 1, "method": method, "params": params}
            message = json.dumps(request) + "\n"
            sock.send(message.encode())
            response_data = b""
            start_time = time.time()
            while b"\n" not in response_data:
                if time.time() - start_time > timeout:
                    raise TimeoutError("Read timeout")
                try:
                    sock.settimeout(1)
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    response_data += chunk
                except TimeoutError:
                    if time.time() - start_time > timeout:
                        raise TimeoutError("Read timeout")
                    continue
            if not response_data:
                raise ValidationError(self.env._("No response from Electrum server"))
            response_text = response_data.decode().strip()
            if not response_text:
                raise ValidationError(self.env._("Empty response from Electrum server"))
            response = json.loads(response_text)
            if response.get("error"):
                raise ValidationError(
                    self.env._("Electrum server error: %s", response["error"])
                ) from None
            return response.get("result", [])
        except TimeoutError as e:
            error_msg = f"Timeout connecting to {host}:{port} (timeout: {timeout}s)"
            _logger.error(error_msg)
            raise ValidationError(error_msg) from e
        except socket.gaierror as e:
            error_msg = f"DNS resolution failed for {host}: {e!s}"
            _logger.error(error_msg)
            raise ValidationError(error_msg) from e
        except ConnectionRefusedError as e:
            error_msg = f"Connection refused by {host}:{port}"
            _logger.error(error_msg)
            raise ValidationError(error_msg) from e
        except ssl.SSLError as e:
            error_msg = f"SSL error connecting to {host}:{port}: {e!s}"
            _logger.error(error_msg)
            raise ValidationError(error_msg) from e
        except json.JSONDecodeError as e:
            error_msg = f"Invalid JSON response from {host}:{port}: {e!s}"
            _logger.error(error_msg)
            raise ValidationError(error_msg) from e
        except Exception as e:
            error_msg = f"Electrum request to {host}:{port} failed: {e!s}"
            _logger.error(error_msg)
            raise ValidationError(error_msg) from e
        finally:
            if sock:
                try:
                    sock.close()
                except Exception as exc:  # noqa: BLE001
                    _logger.debug("Electrum fallback failed: %s", exc, exc_info=True)

    def _create_electrum_connection(self, host, port, use_ssl, timeout=None):
        """Create and return a connected socket for reuse"""
        if timeout is None:
            timeout = self._get_server_timeout(host, port)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        if use_ssl:
            context = ssl.create_default_context()
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            sock = context.wrap_socket(sock, server_hostname=host)
        _logger.info(
            f"Creating persistent connection to Electrum server: {host}:{port} (SSL: {use_ssl})"
        )
        sock.connect((host, port))
        return sock

    def _electrum_request_with_connection(self, sock, method, params):
        """Make request using existing socket connection"""

        request = {"id": 1, "method": method, "params": params}
        message = json.dumps(request) + "\n"
        sock.send(message.encode())
        response_data = b""
        start_time = time.time()
        timeout = 30
        while b"\n" not in response_data:
            if time.time() - start_time > timeout:
                raise TimeoutError("Read timeout")
            try:
                sock.settimeout(1)
                chunk = sock.recv(4096)
                if not chunk:
                    break
                response_data += chunk
            except TimeoutError:
                if time.time() - start_time > timeout:
                    raise TimeoutError("Read timeout")
                continue
        if not response_data:
            raise ValidationError(self.env._("No response from Electrum server"))
        response_text = response_data.decode().strip()
        if not response_text:
            raise ValidationError(self.env._("Empty response from Electrum server"))
        response = json.loads(response_text)
        if response.get("error"):
            raise ValidationError(
                self.env._("Electrum server error: %s", response["error"])
            ) from None
        return response.get("result", [])

    def _get_server_timeout(self, host, port):
        """Get timeout setting for a specific server or use default"""
        try:
            server = self.env["electrum.server.config"].search(
                [("host", "=", host), ("port", "=", port), ("is_active", "=", True)],
                limit=1,
            )
            if server:
                return server.timeout_seconds
            return 10
        except Exception:
            return 10

    def _get_electrum_config(self, host=None, port=None, use_ssl=None):
        """
        Get Electrum server configuration with priority order:
        1. Method parameters (if provided)
        2. Environment variables
        3. Database settings (from bitcoin.settings)
        4. Default values

        Args:
            host (str): Override hostname
            port (int): Override port
            use_ssl (bool): Override SSL setting

        Returns:
            tuple: (host, port, use_ssl)
        """
        default_host = "electrum.blockstream.info"
        default_port = 50002
        default_ssl = True
        env_host = os.environ.get("ELECTRUM_HOST")
        env_port = os.environ.get("ELECTRUM_PORT")
        env_ssl = os.environ.get("ELECTRUM_USE_SSL")
        db_host = db_port = db_ssl = None
        final_host = host or env_host or db_host or default_host
        final_port = port
        if not final_port:
            try:
                final_port = int(env_port) if env_port else None
            except (ValueError, TypeError):
                final_port = None
        final_port = final_port or db_port or default_port
        final_ssl = use_ssl
        if final_ssl is None:
            if env_ssl is not None:
                final_ssl = env_ssl.lower() in ("true", "1", "yes", "on")
            else:
                final_ssl = db_ssl if db_ssl is not None else default_ssl
        _logger.info(
            f"Electrum config: host={final_host}, port={final_port}, ssl={final_ssl}"
        )
        return (final_host, final_port, final_ssl)

    def _calculate_confirmations(self, height):
        """
        Calculate number of confirmations for a transaction

        Args:
            height (int): Block height (0 for unconfirmed)

        Returns:
            int: Number of confirmations
        """
        if height <= 0:
            return 0
        current_height = self.get_block_height()
        if current_height <= 0:
            raise ValidationError(
                self.env._(
                    "Unable to get current block height for confirmation calculation"
                )
            ) from None
        return max(0, current_height - height + 1)
