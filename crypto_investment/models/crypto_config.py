# -*- coding: utf-8 -*-
"""Data-driven defaults for :mod:`crypto_investment`.

Anything site-specific lives in ``ir.config_parameter`` so deployments do not
need code changes to tune address-derivation behaviour.
"""

DEFAULT_GAP_LIMIT = 20
DEFAULT_MAX_DERIVATION_COUNT = 50

PARAM_GAP_LIMIT = "crypto.investment.gap_limit"
PARAM_MAX_DERIVATION_COUNT = "crypto.investment.max_derivation_count"


def _positive_int_param(env, key, default):
    """Return a positive integer system parameter, falling back to *default*."""
    try:
        value = int(env["ir.config_parameter"].sudo().get_param(key, str(default)))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def get_gap_limit(env):
    return _positive_int_param(env, PARAM_GAP_LIMIT, DEFAULT_GAP_LIMIT)


def get_max_derivation_count(env):
    return _positive_int_param(
        env, PARAM_MAX_DERIVATION_COUNT, DEFAULT_MAX_DERIVATION_COUNT
    )
