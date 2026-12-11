import requests


class LndRestClient:
    """
    LND REST client for making calls to Lightning Network Daemon.

    Uses LND's REST API for communication with LND nodes.
    """

    def __init__(self, rest_url: str, macaroon_hex: str):
        """
        Initialize LND REST client.

        Args:
            rest_url: REST endpoint (e.g., "https://localhost:8080")
            macaroon_hex: Macaroon in hex format
        """
        if not rest_url.startswith(("http://", "https://")):
            rest_url = f"https://{rest_url}"
        self.rest_url = rest_url.rstrip("/")
        self.macaroon_hex = macaroon_hex
        self.session = None

    def connect(self):
        """Establish REST session"""
        try:
            self.session = requests.Session()
            self.session.headers.update(
                {
                    "Grpc-Metadata-macaroon": self.macaroon_hex,
                    "Content-Type": "application/json",
                }
            )
            self.session.verify = True
            response = self.session.get(f"{self.rest_url}/v1/getinfo")
            response.raise_for_status()
            return True
        except Exception as e:
            raise RuntimeError(f"Failed to connect to LND: {e!s}") from e

    def get_info(self) -> dict:
        """
        Get basic node information (equivalent to GetInfo RPC).

        Returns:
            Dictionary with node information
        """
        try:
            if not self.session:
                raise RuntimeError("Not connected to LND. Call connect() first.")
            response = self.session.get(f"{self.rest_url}/v1/getinfo")
            response.raise_for_status()
            return response.json()
        except Exception as e:
            raise RuntimeError(f"Failed to get node info: {e!s}") from e

    def get_wallet_balance(self) -> dict:
        """
        Get wallet balance (equivalent to WalletBalance RPC).

        Returns:
            Dictionary with wallet balance information
        """
        try:
            if not self.session:
                raise RuntimeError("Not connected to LND. Call connect() first.")
            response = self.session.get(f"{self.rest_url}/v1/balance/blockchain")
            response.raise_for_status()
            return response.json()
        except Exception as e:
            raise RuntimeError(f"Failed to get wallet balance: {e!s}") from e

    def get_channel_balance(self) -> dict:
        """
        Get channel balance (equivalent to ChannelBalance RPC).

        Returns:
            Dictionary with channel balance information
        """
        try:
            if not self.session:
                raise RuntimeError("Not connected to LND. Call connect() first.")
            response = self.session.get(f"{self.rest_url}/v1/balance/channels")
            response.raise_for_status()
            return response.json()
        except Exception as e:
            raise RuntimeError(f"Failed to get channel balance: {e!s}") from e

    def list_channels(self) -> dict:
        """
        List channels (equivalent to ListChannels RPC).

        Returns:
            Dictionary with channels information
        """
        try:
            if not self.session:
                raise RuntimeError("Not connected to LND. Call connect() first.")
            response = self.session.get(f"{self.rest_url}/v1/channels")
            response.raise_for_status()
            return response.json()
        except Exception as e:
            raise RuntimeError(f"Failed to list channels: {e!s}") from e

    def list_peers(self) -> dict:
        """
        List peers (equivalent to ListPeers RPC).

        Returns:
            Dictionary with peers information
        """
        try:
            if not self.session:
                raise RuntimeError("Not connected to LND. Call connect() first.")
            response = self.session.get(f"{self.rest_url}/v1/peers")
            response.raise_for_status()
            return response.json()
        except Exception as e:
            raise RuntimeError(f"Failed to list peers: {e!s}") from e

    def list_invoices(
        self,
        num_max_invoices: int = 100,
        index_offset: int = 0,
        *,
        reverse_order: bool = False,
    ) -> dict:
        """
        List invoices (equivalent to ListInvoices RPC).

        Args:
            num_max_invoices: Maximum number of invoices to return
            index_offset: Invoice index offset for pagination
            reverse_order: Return newest-first when True

        Returns:
            Dictionary with invoices information
        """
        try:
            if not self.session:
                raise RuntimeError("Not connected to LND. Call connect() first.")
            params = {
                "num_max_invoices": num_max_invoices,
                "index_offset": str(index_offset),
                "reversed": str(reverse_order).lower(),
            }
            response = self.session.get(f"{self.rest_url}/v1/invoices", params=params)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            raise RuntimeError(f"Failed to list invoices: {e!s}") from e

    def list_payments(
        self,
        max_payments: int = 100,
        index_offset: int = 0,
        *,
        reverse_order: bool = False,
        include_incomplete: bool = False,
    ) -> dict:
        """
        List payments (equivalent to ListPayments RPC).

        Args:
            max_payments: Maximum number of payments to return
            index_offset: Payment index offset for pagination
            reverse_order: Return newest-first when True
            include_incomplete: Include in-flight/failed payments

        Returns:
            Dictionary with payments information
        """
        try:
            if not self.session:
                raise RuntimeError("Not connected to LND. Call connect() first.")
            params = {
                "max_payments": max_payments,
                "index_offset": str(index_offset),
                "reversed": str(reverse_order).lower(),
                "include_incomplete": str(include_incomplete).lower(),
            }
            response = self.session.get(f"{self.rest_url}/v1/payments", params=params)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            raise RuntimeError(f"Failed to list payments: {e!s}") from e

    def lookup_invoice(self, payment_hash: str) -> dict:
        """
        Lookup a specific invoice by payment hash.

        Args:
            payment_hash: Payment hash of the invoice

        Returns:
            Dictionary with invoice information
        """
        try:
            if not self.session:
                raise RuntimeError("Not connected to LND. Call connect() first.")
            response = self.session.get(f"{self.rest_url}/v1/invoice/{payment_hash}")
            response.raise_for_status()
            return response.json()
        except Exception as e:
            raise RuntimeError(f"Failed to lookup invoice: {e!s}") from e

    def pay_invoice(
        self, payment_request: str, fee_limit_sat: int | None = None
    ) -> dict:
        """
        Pay a Lightning invoice (equivalent to SendPaymentSync RPC).

        Args:
            payment_request: Lightning payment request (BOLT11 invoice)
            fee_limit_sat: Maximum fee in satoshis to pay

        Returns:
            Dictionary with payment result
        """
        try:
            if not self.session:
                raise RuntimeError("Not connected to LND. Call connect() first.")
            payload = {"payment_request": payment_request}
            if fee_limit_sat is not None:
                payload["fee_limit"] = {"fixed": str(fee_limit_sat)}
            response = self.session.post(
                f"{self.rest_url}/v1/channels/transactions", json=payload
            )
            response.raise_for_status()
            return response.json()
        except Exception as e:
            raise RuntimeError(f"Failed to pay invoice: {e!s}") from e

    def decode_payment_request(self, payment_request: str) -> dict:
        """
        Decode a Lightning payment request to extract details.

        Args:
            payment_request: Lightning payment request (BOLT11 invoice)

        Returns:
            Dictionary with decoded payment request details
        """
        try:
            if not self.session:
                raise RuntimeError("Not connected to LND. Call connect() first.")
            response = self.session.get(f"{self.rest_url}/v1/payreq/{payment_request}")
            response.raise_for_status()
            return response.json()
        except Exception as e:
            raise RuntimeError(f"Failed to decode payment request: {e!s}") from e

    def close(self):
        """Close REST session"""
        if self.session:
            self.session.close()
            self.session = None
