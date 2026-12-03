# Copyright 2025 Ross Golder
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

{
    'name': 'Crypto Investment Tracking',
    'version': '17.0.1.23.0',
    'author': 'Ross Golder',
    'website': 'https://github.com/OCA/currency',
    'license': 'AGPL-3',
    'category': 'Accounting',
    'summary': 'Track cryptocurrency investments with XPUB monitoring and portfolio management',
    'description': '''
    Comprehensive cryptocurrency investment tracking module with:
    - XPUB-based address monitoring for automatic balance discovery
    - Multi-asset portfolio management (BTC, ETH, and other BIP44 assets)
    - Real-time price feeds and P&L calculations
    - Transaction auto-import from block explorers
    - Secure encrypted storage of XPUB data
    - Integration with Odoo accounting for tax reporting
    ''',
    'depends': [
        'account',
        'base',
        'digest',
        'web',
        'auth_api_key',
    ],
    'external_dependencies': {
        'python': ['requests', 'base58', 'embit'],
    },
    'data': [
        'security/ir.model.access.csv',
        'data/crypto_psbt_data.xml',
        'views/crypto_asset_views.xml',
        'views/crypto_holding_views.xml',
        'views/crypto_transaction_views.xml',
        'views/crypto_xpub_views.xml',
        'views/crypto_psbt_views.xml',
        'views/crypto_investment_menus.xml',
        'data/crypto_investment_cron.xml',
        'data/crypto_investment_data.xml',
        'data/crypto_config_data.xml',
    ],
    'assets': {},
    'installable': True,
    'application': False,
}
