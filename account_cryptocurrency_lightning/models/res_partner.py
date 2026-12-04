# Copyright 2025 Ross Golder
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

from odoo import fields, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    # Plain One2many: Odoo resolves this through the inverse owner_id field.
    # A stored compute here also rewrites the relation as the calling user,
    # which raises an AccessError for users outside the Lightning group.
    lightning_address_ids = fields.One2many('crypto.lightning.address', 'owner_id', string='Lightning Addresses')  # noqa: E501
    lightning_payment_ids = fields.One2many('crypto.lightning.payment', 'partner_id', string='Lightning Payments')  # noqa: E501
