import logging
import os
import threading
import time
import uuid

import requests

from odoo import api, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)
_vault_session_cache = {}
_vault_session_lock = threading.Lock()


class VaultConnector(models.AbstractModel):
    _name = "vault.connector"
    _description = "Vault Connector"

    @api.model
    def _get_kv_store_name(self):
        """Get the KV store name from environment or generate from database name"""
        kv_store = os.environ.get("VAULT_KV_STORE")
        if not kv_store:
            db_name = self.env.cr.dbname
            kv_store = f"odoo-{db_name}"
        return kv_store

    @api.model
    def _get_vault_token(self):
        """Get a valid Vault token, using AppRole login or cached static token.

        Supports three auth methods in order of preference:
        1. AppRole: VAULT_ROLE_ID + VAULT_SECRET_ID (with auto-renewal)
        2. Static token: legacy VAULT_TOKEN env var (for backward compatibility)
        3. None: raises exception if neither is available
        """
        vault_addr = os.environ.get("VAULT_ADDR")
        role_id = os.environ.get("VAULT_ROLE_ID")
        secret_id = os.environ.get("VAULT_SECRET_ID")
        static_token = os.environ.get("VAULT_TOKEN")
        with _vault_session_lock:
            current_time = time.time()
            if (
                _vault_session_cache.get("token")
                and _vault_session_cache.get("expires_at", 0) > current_time + 60
            ):
                return _vault_session_cache["token"]
            if _vault_session_cache.get("token"):
                try:
                    headers = {"X-Vault-Token": _vault_session_cache["token"]}
                    renew_url = f"{vault_addr}/v1/auth/token/renew-self"
                    response = requests.post(
                        renew_url, headers=headers, verify=True, timeout=5
                    )
                    if response.status_code == 200:
                        data = response.json()
                        lease_duration = data.get("auth", {}).get(
                            "lease_duration", 3600
                        )
                        _vault_session_cache["expires_at"] = (
                            current_time + lease_duration
                        )
                        return _vault_session_cache["token"]
                except Exception as e:
                    _logger.debug("Vault token renewal failed: %s", e)
            if role_id and secret_id:
                try:
                    login_url = f"{vault_addr}/v1/auth/approle/login"
                    response = requests.post(
                        login_url,
                        json={"role_id": role_id, "secret_id": secret_id},
                        verify=True,
                        timeout=5,
                    )
                    response.raise_for_status()
                    data = response.json()
                    token = data["auth"]["client_token"]
                    lease_duration = data["auth"].get("lease_duration", 3600)
                    _vault_session_cache["token"] = token
                    _vault_session_cache["expires_at"] = current_time + lease_duration
                    return token
                except Exception as e:
                    raise UserError(
                        self.env._("AppRole login to Vault failed: %s", e)
                    ) from e
            if static_token:
                _vault_session_cache["token"] = static_token
                _vault_session_cache["expires_at"] = current_time + 86400
                return static_token
            raise UserError(
                self.env._(
                    "Vault authentication not configured. Either set VAULT_ROLE_ID+VAULT_SECRET_ID (AppRole) or VAULT_TOKEN (static token) environment variables."
                )
            )

    @api.model
    def check_vault_status(self):
        """Check if vault is accessible and unsealed"""
        vault_addr = os.environ.get("VAULT_ADDR")
        if not vault_addr:
            return {
                "accessible": False,
                "error": "VAULT_ADDR environment variable must be set",
            }
        try:
            vault_token = self._get_vault_token()
        except Exception as e:
            return {"accessible": False, "error": f"Vault authentication failed: {e!s}"}
        try:
            status_url = f"{vault_addr}/v1/sys/seal-status"
            response = requests.get(status_url, verify=True, timeout=5)
            response.raise_for_status()
            status_data = response.json()
            if status_data.get("sealed", True):
                return {"accessible": False, "error": "Vault is sealed"}
            headers = {"X-Vault-Token": vault_token}
            auth_url = f"{vault_addr}/v1/auth/token/lookup-self"
            auth_response = requests.get(
                auth_url, headers=headers, verify=True, timeout=5
            )
            if auth_response.status_code == 403:
                return {
                    "accessible": False,
                    "error": "Vault token is invalid or expired",
                }
            elif auth_response.status_code != 200:
                return {
                    "accessible": False,
                    "error": f"Vault authentication failed: {auth_response.status_code}",
                }
            return {"accessible": True, "error": None}
        except requests.exceptions.Timeout:
            return {"accessible": False, "error": "Vault connection timeout"}
        except requests.exceptions.ConnectionError:
            return {"accessible": False, "error": "Cannot connect to Vault server"}
        except Exception as e:
            return {"accessible": False, "error": f"Vault status check failed: {e!s}"}

    @api.model
    def get_secret(self, secret_id):
        vault_addr = os.environ.get("VAULT_ADDR")
        if not vault_addr:
            raise UserError(self.env._("VAULT_ADDR environment variable must be set."))
        vault_token = self._get_vault_token()
        if not secret_id:
            raise ValidationError(self.env._("Secret ID cannot be empty")) from None
        try:
            uuid.UUID(secret_id)
        except ValueError:
            raise ValidationError(self.env._("Invalid secret ID format")) from None
        vault_status = self.check_vault_status()
        if not vault_status["accessible"]:
            raise UserError(
                self.env._("Vault is not accessible: %s", vault_status["error"])
            )
        kv_store = self._get_kv_store_name()
        headers = {"X-Vault-Token": vault_token}
        url = f"{vault_addr}/v1/{kv_store}/data/{secret_id}"
        try:
            response = requests.get(url, headers=headers, verify=True, timeout=30)
            response.raise_for_status()
            return response.json()["data"]["data"]
        except requests.exceptions.RequestException as e:
            if hasattr(e, "response") and e.response is not None:
                if e.response.status_code == 403:
                    raise UserError(
                        self.env._(
                            "Access denied: Vault token may be invalid or expired"
                        )
                    ) from e
                elif e.response.status_code == 404:
                    raise UserError(
                        self.env._("Secret '%s' not found in Vault", secret_id)
                    ) from e
                elif e.response.status_code == 503:
                    raise UserError(self.env._("Vault is sealed or unavailable")) from e
            raise UserError(
                self.env._("Failed to retrieve secret from Vault: %s", e)
            ) from e

    @api.model
    def get_kv_field(self, path, field):
        """Return one field of a KV v2 secret at an arbitrary path.

        ``path`` is ``<mount>/<key>``, for example ``tenants/family/odoo``. Unlike
        get_secret(), the mount is not derived from the database name and the key is
        not required to be a UUID. Raises if the field is missing.
        """
        vault_addr = os.environ.get("VAULT_ADDR")
        if not vault_addr:
            raise UserError(self.env._("VAULT_ADDR environment variable must be set."))
        mount, _sep, key = (path or "").partition("/")
        if not mount or not key:
            raise UserError(self.env._("Invalid Vault path %r", path)) from None
        vault_token = self._get_vault_token()
        vault_status = self.check_vault_status()
        if not vault_status["accessible"]:
            raise UserError(
                self.env._("Vault is not accessible: %s", vault_status["error"])
            )
        url = f"{vault_addr}/v1/{mount}/data/{key}"
        try:
            response = requests.get(
                url, headers={"X-Vault-Token": vault_token}, verify=True, timeout=30
            )
            response.raise_for_status()
            data = response.json()["data"]["data"]
        except requests.exceptions.RequestException as e:
            raise UserError(
                self.env._(
                    "Failed to read Vault path %(arg0)s: %(arg1)s", arg0=path, arg1=e
                )
            ) from e
        if field not in data:
            raise UserError(
                self.env._(
                    "Field %(field)r not found at Vault path %(path)s",
                    field=field,
                    path=path,
                )
            )
        return data[field]

    @api.model
    def set_secret(self, secret_id, data):
        vault_addr = os.environ.get("VAULT_ADDR")
        if not vault_addr:
            raise UserError(self.env._("VAULT_ADDR environment variable must be set."))
        vault_token = self._get_vault_token()
        if not secret_id:
            raise ValidationError(self.env._("Secret ID cannot be empty")) from None
        try:
            uuid.UUID(secret_id)
        except ValueError:
            raise ValidationError(self.env._("Invalid secret ID format")) from None
        kv_store = self._get_kv_store_name()
        headers = {"X-Vault-Token": vault_token}
        url = f"{vault_addr}/v1/{kv_store}/data/{secret_id}"
        try:
            response = requests.post(
                url, headers=headers, json={"data": data}, verify=True, timeout=30
            )
            response.raise_for_status()
            return True
        except requests.exceptions.RequestException as e:
            raise UserError(self.env._("Failed to set secret in Vault: %s", e)) from e
