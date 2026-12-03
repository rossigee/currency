# Crypto Investment Tracking

Comprehensive cryptocurrency portfolio management with XPUB monitoring, price feeds, and
tax reporting integration.

## Overview

The Crypto Investment Tracking module provides enterprise-grade cryptocurrency
investment management directly within Odoo. Monitor multiple assets and addresses with
automatic price feeds, real-time P&L calculations, and tax reporting integration for
regulatory compliance.

## Features

- **XPUB Monitoring (in progress)**: Derive addresses from XPUBs and scan/sync on-chain
  activity (Bitcoin Core read-only integration preferred).
- **Multi-Asset Models**: BTC-focused on-chain flow is currently most mature; other
  assets remain partial.
- **Price/Valuation (optional)**: Price fields exist; reconciliation flows must not
  depend on fake fiat conversion.
- **Transaction Import**: Bitcoin Core XPUB sync scaffold and Wallet of Satoshi import
  paths exist; idempotency/reorg handling is being hardened.
- **Statement-Line Reconciliation**: Confirmed crypto txs can emit bank statement lines
  for BTC journal reconciliation (configurable).
- **Security Boundaries**: No xprv/private keys in Odoo; use watch-only Core wallet and
  Vault/ExternalSecret namespaced SecretStore for RPC auth.
- **P&L/Tax Reporting**: Not finalized (decision 4).

## Installation

1. Install the module:

   ```bash
   odoo-bin -d database_name -i crypto_investment
   ```

2. Grant appropriate permissions to users who should access crypto holdings:

   - Navigate to **Settings → Users → Security** and assign crypto investment groups

3. Configure price feed sources (see Configuration section)

## Configuration

### Bitcoin Core (read-only, preferred for XPUB/on-chain)

Configure via `ir.config_parameter` or environment variables (secrets should come from
Vault/ExternalSecret, never git):

- `crypto.bitcoin_core.url` / `BITCOIN_CORE_RPC_URL` - e.g.
  `http://bitcoin.bitcoin.svc:8332`
- `crypto.bitcoin_core.rpc_user` / `BITCOIN_CORE_RPC_USER`
- `crypto.bitcoin_core.rpc_password` / `BITCOIN_CORE_RPC_PASSWORD`
- `crypto.bitcoin_core.network` / `BITCOIN_CORE_NETWORK` - `main`, `test`, `signet`,
  `regtest`
- `crypto.bitcoin_core.wallet` / `BITCOIN_CORE_WALLET` - watch-only wallet name (no
  private keys)
- `crypto.bitcoin_core.timeout` - RPC timeout seconds
- `crypto.xpub_core.auto_create_statement_lines` - `True`/`False` (default `True`)
- `crypto.xpub_core.statement_journal_code` - default `BTC`
- `crypto.xpub_core.statement_journal_id` - explicit journal id override

Security boundaries:

- Odoo must not receive xprv/private keys or a full-admin Core cookie.
- Use a dedicated watch-only descriptor wallet for XPUB imports.
- Use namespaced SecretStore/ExternalSecret for RPC credentials; never
  ClusterSecretStore.
- Event-driven sync: POST `/crypto/bitcoin/core/sync` with Bearer `auth.api.key`;
  optional `crypto_investment/scripts/bitcoin_zmq_watcher.py` subscribes ZMQ and
  triggers sync. 5-minute cron remains fallback.

### API Keys & External Services

Configure these ir.config_parameters in **Settings → Technical → Parameters**:

- `crypto_investment.price_feed_api` - Price data provider API key (CoinGecko, etc.)
- `crypto_investment.blockchain_api_key` - Block explorer API key (BlockCypher, etc.)
- `crypto_investment.exchange_rate_source` - Primary exchange for price reference

### Create Crypto Assets

1. Navigate to **Accounting → Crypto Investment → Assets**
2. Create an asset for each cryptocurrency:
   - **Symbol**: e.g., BTC, ETH (must match BIP44 derivation paths)
   - **Full Name**: Bitcoin, Ethereum, etc.
   - **Decimals**: Satoshis (8), Wei (18), etc.
   - **Blockchain**: Bitcoin mainnet, Ethereum mainnet, etc.

### Add XPUB Monitoring

1. Go to **Accounting → Crypto Investment → XPUB Monitors**
2. Add new XPUB entry:

   - **XPUB String**: Extended public key (starts with `xpub`, `ypub`, `zpub`)
   - **Asset**: Select corresponding crypto asset
   - **Description**: Label for the key (e.g., "Hardware Wallet - Ledger")
   - **Account Path**: BIP44 derivation path (default m/0/0 for most wallets)
   - **Active**: Enable monitoring

3. Save; the system will:
   - Validate XPUB format
   - Discover current addresses and balances
   - Begin tracking for updates

### Link to Accounting

1. Navigate to **Accounting → Crypto Investment → Holdings**
2. For each holding, link to:
   - **Asset Account**: GL account for the crypto asset (Balance Sheet)
   - **Unrealized Gains Account**: For P&L tracking
   - **Exchange Gains/Losses Account**: For realized P&L

## Usage

### Monitor Portfolio

**Dashboard View**:

1. Go to **Accounting → Crypto Investment → Dashboard**
2. View:
   - Total portfolio value in base currency
   - Asset allocation breakdown
   - 24h price changes and P&L
   - Holdings sorted by value

**Holdings Detail**:

1. Navigate to **Accounting → Crypto Investment → Holdings**
2. For each asset, see:
   - Current balance and valuation
   - Cost basis and realized gains
   - Transaction history
   - Linked accounting entries

### Import Transactions

Transactions are auto-imported via cron job (runs hourly by default). To manually sync:

1. Open a holding record
2. Click **Sync from Blockchain**
3. System fetches latest transactions from block explorer
4. New transactions are created as `crypto.transaction` records
5. Corresponding accounting entries are generated

### Generate Tax Reports

1. Go to **Accounting → Crypto Investment → Tax Reports**
2. Select date range (calendar year for most tax jurisdictions)
3. Configure tax treatment:
   - FIFO/LIFO cost basis calculation
   - Long-term vs. short-term holding periods
   - Wash sale handling (if applicable)
4. Export report for tax filing

## Technical Details

### Dependencies

- `account` - Core accounting module
- `base` - Core Odoo
- `digest` - For email digest summaries
- `web` - UI framework

### External Python Dependencies

- `requests` - HTTP library for API calls to exchanges and block explorers

### Data Models

**crypto.asset** - Cryptocurrency definition (BTC, ETH, etc.)

- Blockchain identity and decimals
- Current/historical price feeds
- Display and reporting configuration

**crypto.xpub** - Extended public key for address derivation

- XPUB string and BIP44 path
- Active status and last sync timestamp
- Derived addresses and their balances

**crypto.holding** - Current position in a specific asset

- Balance and valuation in base currency
- Cost basis and realized gains
- Links to GL accounts for accounting

**crypto.transaction** - Individual transaction from blockchain

- From/to addresses, amount, fee
- Timestamp and blockchain confirmation
- Linked account move for journal entry

### Cron Jobs

- **XPUB Core Sync (5 min, fallback)**: `cron_sync_xpub_core_transactions` polls Bitcoin
  Core via read-only RPC; event-driven webhook/ZMQ watcher can trigger sync.
- Legacy/disabled jobs may remain for manual compatibility; do not assume all
  README-listed jobs are active.

### API Integrations

**Block Explorer APIs**:

- BlockCypher (Bitcoin, Ethereum) - address and transaction queries
- Etherscan (Ethereum) - ERC-20 token support

**Price Feed APIs**:

- CoinGecko (free tier available)
- CoinMarketCap (requires API key)

## Security Considerations

### XPUB Storage

- XPUBs are **encrypted at rest** using Odoo's built-in encryption
- **Never store private keys** (xprv) in this system; use only public keys (xpub)
- XPUBs cannot derive private keys, only receive addresses
- Restrict access via group permissions

### API Keys

- All API keys should be stored in Odoo's Secrets Manager or environment variables
- Never commit API keys to version control
- Use restricted API keys with read-only permissions from exchanges/explorers

### Accounting Security

- Link crypto assets to secure GL accounts with proper access controls
- Enable audit logs for all cryptocurrency-related journal entries
- Use separate bank accounts and cost centers for crypto transactions

## Testing

Run module tests through the Odoo 17 module test runner / odoo-cash-management CI
workflow. Tests currently cover selected XPUB derivation, Bitcoin Core adapter
readiness/allowlist, and transaction statement-line behavior; e2e/regtest coverage is
still expanding.

## Reconciliation vs P&L (current status)

- Current focus: BTC journal reconciliation and statement-line correctness (decision 4).
- Mempool txs are draft, 1 confirmation creates confirmed state,
  conflicted/reorg-missing txs are cancelled/flagged; statement lines are not
  auto-removed.
- P&L/tax lots are **not yet finalized**. Before enabling P&L: define cost basis source,
  internal transfer classification, fee treatment, confirmation policy, FIFO/avg/LIFO
  selection, and unknown-cost handling. Do not treat transfer_in as taxable acquisition
  by default.

## Known Limitations

- XPUB derivation supports core single-sig paths; multisig is partial. Taproot/BIP86 is
  explicitly fail-closed until bech32m/taptweak implementation is complete and
  Core-validated (decision 6).
- Bitcoin Core integration is read-only and requires watch-only wallet/descriptors; no
  xprv/admin cookie to Odoo.
- Price feeds/valuation are optional; reconciliation does not rely on fake fiat
  conversion.
- Tax lot selection/FIFO/LIFO/weighted-average remain follow-up work (decision 4).

## Troubleshooting

**No addresses detected for XPUB**:

- Verify XPUB format (should start with xpub/ypub/zpub)
- Check BIP44 derivation path (default is m/0/0)
- Ensure blockchain API key is valid

**Stale prices in dashboard**:

- Check price feed cron is active: **Settings → Automation → Scheduled Actions**
- Verify API key has sufficient quota
- Check for API rate-limiting errors in logs

**Missing accounting entries**:

- Ensure GL accounts are linked in holding configuration
- Check that posting user has permission to create journal entries
- Review logs for blockchain sync errors

## Support & Maintenance

- **Author**: Ross Golder
- **Website**: https://golder.org
- **License**: AGPL-3.0 or later

## Changelog

### 17.0.1.0.0

- Initial release
- XPUB-based address monitoring
- Multi-asset portfolio management
- Price feed integration
- Transaction auto-import
- Tax reporting framework
