# -*- coding: utf-8 -*-
"""Role names on the user form, area switches and settings."""
from odoo import api, fields, models

from .compat import has_group_field

ROLES = [("reception", "Reception"), ("nurse", "Nurse"), ("doctor", "Doctor"), ("pharmacist", "Pharmacy"),
         ("lab", "Laboratory"), ("billing", "Billing"), ("manager", "Clinic Administrator")]


class ResGroups(models.Model):
    _inherit = "res.groups"

    @api.model
    def _clinic_show_roles(self):
        """Give each role its own line on the user form: a privilege from Odoo 19 on, a category on Odoo 18."""
        category = self.env.ref("scidecs_clinic.module_category_clinic")
        for n, (key, label) in enumerate(ROLES):
            group = self.env.ref("scidecs_clinic.group_clinic_" + key)
            if "privilege_id" in self._fields:
                xmlid = "scidecs_clinic.privilege_clinic_" + key
                if not self.env.ref(xmlid, raise_if_not_found=False):
                    self.env["res.groups.privilege"]._load_records([{"xml_id": xmlid, "noupdate": True, "values": {
                        "name": label, "category_id": category.id, "sequence": n}}])
                group.privilege_id = self.env.ref(xmlid)
            else:
                group.category_id = category

    @api.model
    def _clinic_first_roles(self):
        """On installation only: the administrator gets every role, so that the app can be tried straight away."""
        groups = self.browse()
        for key, _label in ROLES:
            groups |= self.env.ref("scidecs_clinic.group_clinic_" + key)
        self.env.ref("base.user_admin").write({has_group_field(self.env): [(4, group.id) for group in groups]})


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    group_clinic_use_pharmacy = fields.Boolean(string="Pharmacy", implied_group="scidecs_clinic.group_clinic_use_pharmacy")
    group_clinic_use_lab = fields.Boolean(string="Laboratory", implied_group="scidecs_clinic.group_clinic_use_lab")
    group_clinic_use_beds = fields.Boolean(string="Inpatients", implied_group="scidecs_clinic.group_clinic_use_beds")
    clinic_tz = fields.Selection(related="company_id.clinic_tz", readonly=False)
    clinic_pharmacy_location_id = fields.Many2one(related="company_id.clinic_pharmacy_location_id", readonly=False)
    clinic_invoice_detail = fields.Selection(related="company_id.clinic_invoice_detail", readonly=False)
    clinic_print_footer = fields.Char(related="company_id.clinic_print_footer", readonly=False)
