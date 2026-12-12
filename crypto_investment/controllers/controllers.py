import json
import logging

from odoo import http
from odoo.exceptions import AccessDenied
from odoo.http import request

_logger = logging.getLogger(__name__)


class CryptoInvestmentController(http.Controller):
    def _json_response(self, data, status=200):
        return request.make_response(
            json.dumps(data),
            status=status,
            headers=[("Content-Type", "application/json")],
        )

    def _check_bearer_api_key(self):
        auth_header = request.httprequest.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            raise AccessDenied(request.env._("Missing or invalid Authorization header"))
        key = auth_header[7:]
        api_key_rec = (
            request.env["auth.api.key"].sudo().search([("key", "=", key)], limit=1)
        )
        if not api_key_rec:
            raise AccessDenied(request.env._("Invalid API key"))
        return api_key_rec.user_id

    @http.route(
        "/crypto/price/<string:symbol>", type="jsonrpc", auth="user", methods=["GET"]
    )
    def get_crypto_price(self, symbol):
        """Get current price for a crypto symbol"""
        return {"symbol": symbol, "price": 0.0, "error": "Not implemented yet"}

    @http.route(
        "/crypto/bitcoin/core/sync",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
    )
    def trigger_bitcoin_core_sync(self):
        """Trigger XPUB Core sync (event-driven webhook fallback to cron)."""
        try:
            self._check_bearer_api_key()
            result = (
                request.env["crypto.investment.holding"]
                .sudo()
                .cron_sync_xpub_core_transactions()
            )
            return self._json_response({"status": "ok", "result": result})
        except AccessDenied as e:
            return self._json_response({"status": "error", "error": str(e)}, status=401)
        except Exception as e:
            _logger.exception("Bitcoin Core sync trigger failed")
            return self._json_response({"status": "error", "error": str(e)}, status=500)
