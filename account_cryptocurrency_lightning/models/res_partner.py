# Copyright 2025 Ross Golder
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

from odoo import fields, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    lightning_address_ids = fields.One2many('crypto.lightning.address', 'owner_id', string='Lightning Addresses', compute='_compute_crypto_lightning_address_ids', store=True, readonly=False)  # noqa: E501
    lightning_payment_ids = fields.One2many('crypto.lightning.payment', 'partner_id', string='Lightning Payments')  # noqa: E501

    def _compute_crypto_lightning_address_ids(self):
        # The Lightning tab is restricted to Lightning users, but this stored
        # field is recomputed whenever any user saves a partner. Read the
        # addresses with sudo so non-Lightning users don't hit an ACL error.
        Address = self.env['crypto.lightning.address'].sudo()
        addresses = Address.search([('owner_id', 'in', self.ids)])
        by_owner = {}
        for address in addresses:
            owner_id = address.owner_id.id
            by_owner.setdefault(owner_id, self.env['crypto.lightning.address'])
            by_owner[owner_id] |= address
        empty = self.env['crypto.lightning.address']
        for partner in self:
            partner.lightning_address_ids = by_owner.get(partner.id, empty)
