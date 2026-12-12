from datetime import datetime

from odoo.tests.common import TransactionCase


class TestCryptoMobileExpenseE2E(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.module_installed = (
            cls.env["ir.module.module"]
            .sudo()
            .search(
                [("name", "=", "mobile_expense_capture"), ("state", "=", "installed")],
                limit=1,
            )
        )
        if not cls.module_installed:
            return
        cls.company = cls.env.company
        cls.asset = cls.env["crypto.investment.asset"].create(
            {
                "name": "Bitcoin",
                "symbol": "BTC",
                "asset_type": "crypto",
                "current_price": 50000.0,
            }
        )
        cls.holding = cls.env["crypto.investment.holding"].create(
            {"asset_id": cls.asset.id, "holding_type": "manual", "quantity": 1.0}
        )

    def setUp(self):
        super().setUp()
        if not self.module_installed:
            self.skipTest("mobile_expense_capture not installed")

    def test_crypto_statement_line_matches_mobile_expense_btc(self):
        btc = self.env.ref("base.BTC", raise_if_not_found=False)
        if not btc:
            btc = self.env["res.currency"].create(
                {"name": "BTC", "symbol": "₿", "rounding": 1e-06, "decimal_places": 6}
            )
        btc.active = True
        rate_date = datetime.now().date()
        self.env["res.currency.rate"].search(
            [("currency_id", "=", btc.id), ("company_id", "=", self.company.id)]
        ).unlink()
        company_thb = self.company.currency_id.name == "THB"
        self.env["res.currency.rate"].create(
            {
                "currency_id": btc.id,
                "company_id": self.company.id,
                "name": rate_date,
                "rate": 1.0 / 2000000.0 if company_thb else 1.0,
            }
        )
        if not company_thb:
            thb = self.env.ref("base.THB")
            thb.active = True
            self.env["res.currency.rate"].search(
                [("currency_id", "=", thb.id), ("company_id", "=", self.company.id)]
            ).unlink()
            self.env["res.currency.rate"].create(
                {
                    "currency_id": thb.id,
                    "company_id": self.company.id,
                    "name": rate_date,
                    "rate": 2000000.0,
                }
            )
        suspense = self.env["account.account"].create(
            {
                "code": "1010.BTCE2E",
                "name": "BTC E2E Suspense",
                "account_type": "asset_current",
                "company_id": self.company.id,
            }
        )
        btc_journal = self.env["account.journal"].create(
            {
                "name": "BTC E2E Journal",
                "code": "BTCE",
                "type": "bank",
                "currency_id": btc.id,
                "company_id": self.company.id,
                "suspense_account_id": suspense.id,
            }
        )
        tx = self.env["crypto.investment.transaction"].create(
            {
                "asset_id": self.asset.id,
                "holding_id": self.holding.id,
                "transaction_type": "transfer_out",
                "quantity": 0.00025,
                "price": 0.0,
                "timestamp": datetime.combine(rate_date, datetime.min.time()),
                "tx_hash": "e2e-btc-mobile-expense-1",
                "source": "xpub_core",
                "source_ref": "e2e-btc-mobile-expense-1:addr",
                "sync_state": "confirmed",
            }
        )
        line = tx.create_bank_statement_line(btc_journal)
        self.assertTrue(line)
        self.assertEqual(line.journal_id, btc_journal)
        payment_method = self.env["mobile.expense.payment.method"].create(
            {"name": "BTC E2E", "journal_id": btc_journal.id, "kind": "bank"}
        )
        category = self.env.ref(
            "mobile_expense_capture.mobile_expense_category_food_dining"
        )
        expense_account = self.env["account.account"].search(
            [("code", "=", "520312"), ("company_id", "=", self.company.id)], limit=1
        )
        if not expense_account:
            expense_account = self.env["account.account"].create(
                {
                    "code": "520312",
                    "name": "Food & Dining",
                    "account_type": "expense",
                    "company_id": self.company.id,
                }
            )
        category.account_id = expense_account
        submission_currency = (
            self.env.ref("base.THB") if not company_thb else self.company.currency_id
        )
        submission = self.env["mobile.expense.submission"].create(
            {
                "external_id": f"e2e_btc_{datetime.now().timestamp()}",
                "user_id": self.env.user.id,
                "amount": 500.0,
                "currency_id": submission_currency.id,
                "expense_timestamp": datetime.combine(rate_date, datetime.min.time()),
                "category_id": category.id,
                "merchant": "BTC Payment",
                "description": "Paid in BTC",
                "payment_method_id": payment_method.id,
                "state": "reviewed",
            }
        )
        submission.action_convert_to_accounting()
        self.assertEqual(submission.state, "converted")
        self.assertEqual(submission.statement_line_id, line)
        self.assertEqual(tx.statement_line_id, line)
