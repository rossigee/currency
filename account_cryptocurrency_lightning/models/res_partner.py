from odoo import fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"
    # Plain One2many: Odoo resolves this through the inverse owner_id field.
    # A stored compute here crashes partner forms (the compute method it
    # referenced does not exist) and rewrites the relation as the calling user.
    lightning_address_ids = fields.One2many(
        "crypto.lightning.address",
        "owner_id",
        string="Lightning Addresses",
    )
    lightning_payment_ids = fields.One2many(
        "crypto.lightning.payment", "partner_id", string="Lightning Payments"
    )
