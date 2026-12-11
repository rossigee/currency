from odoo import fields, models
from odoo.exceptions import ValidationError


class WizardBitcoinXpub(models.TransientModel):
    _name = "wizard.bitcoin.xpub"
    _description = "Bitcoin XPUB Wizard"
    name = fields.Char(required=True)
    xpub = fields.Char(string="XPUB", required=True)

    def validate_and_save_xpub(self):
        if not self._validate_xpub(self.xpub):
            raise ValidationError(
                self.env._("Invalid XPUB format. Please enter a valid XPUB string.")
            ) from None
        self.env["crypto.bitcoin.public.key"].create(
            {"name": "New Bitcoin Public Key", "xpub": self.xpub}
        )
        return {"type": "ir.actions.act_window_close"}

    def _validate_xpub(self, xpub):
        return self.env["crypto.bitcoin.public.key"]._validate_xpub(xpub)
