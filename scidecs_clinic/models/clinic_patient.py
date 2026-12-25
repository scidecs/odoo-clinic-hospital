# -*- coding: utf-8 -*-
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .compat import sql_constraints

CLINICAL = "scidecs_clinic.group_clinic_clinical"
CARE = "scidecs_clinic.group_clinic_nurse"


class ClinicPatient(models.Model):
    _name = "clinic.patient"
    _description = "Patient"
    _inherit = ["clinic.lock.mixin", "clinic.log.mixin", "mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _rec_names_search = ["name", "mrn", "phone"]
    _check_company_auto = True
    _clinic_sequence = ("mrn", "clinic.patient")

    name = fields.Char(string="Full Name", required=True, tracking=True, index="trigram")
    mrn = fields.Char(string="Patient No.", readonly=True, copy=False, index=True)
    active = fields.Boolean(default=True, tracking=True)
    company_id = fields.Many2one("res.company", string="Company", required=True, index=True,
                                 default=lambda self: self.env.company)
    image_1920 = fields.Image(string="Photo", max_width=1920, max_height=1920)
    image_128 = fields.Image(string="Small Photo", related="image_1920", max_width=128, max_height=128, store=True)
    sex = fields.Selection([("male", "Male"), ("female", "Female"), ("other", "Other")], tracking=True)
    birth_date = fields.Date(string="Date of Birth", tracking=True)
    birth_estimated = fields.Boolean(string="Estimated", help="The date was worked out from the age the patient gave.")
    age_years = fields.Integer(string="Age (Years)", compute="_compute_age", inverse="_inverse_age_years")
    age = fields.Char(compute="_compute_age")
    phone = fields.Char(tracking=True, index=True)
    email = fields.Char()
    street = fields.Char()
    city = fields.Char()
    zip = fields.Char(string="PIN / ZIP")
    guardian = fields.Char(string="Guardian / Next of Kin")
    guardian_phone = fields.Char(string="Guardian Phone")
    partner_id = fields.Many2one(
        "res.partner", string="Bill To", check_company=True, copy=False, ondelete="restrict",
        help="Contact that receives the invoices: the patient, a parent or an employer. "
             "Empty: a contact with the name and phone is created with the first invoice.")
    duplicate_ids = fields.Many2many("clinic.patient", compute="_compute_duplicates", string="Possible Duplicates")
    duplicate_names = fields.Char(compute="_compute_duplicates")

    # Clinical fields: never sent to reception or billing.
    blood_group = fields.Selection([(g, g) for g in ("A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-")], groups=CLINICAL)
    allergy_ids = fields.One2many("clinic.allergy", "patient_id", string="Allergies", groups=CLINICAL)
    no_known_allergies = fields.Boolean(string="No Known Allergies", groups=CLINICAL,
                                        help="The patient was asked and reported none.")
    allergy_state = fields.Selection([("unknown", "Not asked"), ("none", "None known"), ("yes", "Has allergies")],
                                     compute="_compute_allergy", groups=CLINICAL)
    allergy_summary = fields.Char(string="Allergy Summary", compute="_compute_allergy", groups=CLINICAL)
    medical_history = fields.Text(string="Long-term Conditions and History", groups=CARE)

    appointment_ids = fields.One2many("clinic.appointment", "patient_id")
    visit_ids = fields.One2many("clinic.visit", "patient_id", groups=CARE)
    appointment_count = fields.Integer(compute="_compute_appointment_count",
                                       groups="scidecs_clinic.group_clinic_reception,scidecs_clinic.group_clinic_nurse")
    visit_count = fields.Integer(compute="_compute_visit_count", groups=CARE)
    lab_count = fields.Integer(compute="_compute_lab_count",
                               groups="scidecs_clinic.group_clinic_nurse,scidecs_clinic.group_clinic_lab")
    charge_total = fields.Monetary(string="To Invoice", compute="_compute_charge_total", groups="scidecs_clinic.group_clinic_billing")
    currency_id = fields.Many2one(related="company_id.currency_id")

    sql_constraints(locals(), ("mrn_uniq", "unique(mrn)", "This patient number is already used."))

    @api.depends("name", "mrn")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = "%s [%s]" % (rec.name, rec.mrn) if rec.mrn else rec.name or ""

    @api.depends("birth_date")
    def _compute_age(self):
        today = fields.Date.context_today(self)
        for rec in self:
            rec.age_years, rec.age = 0, False
            if rec.birth_date and rec.birth_date <= today:
                d = relativedelta(today, rec.birth_date)
                rec.age_years = d.years
                if d.years >= 2:
                    rec.age = self.env._("%s years", d.years)
                elif d.years or d.months:
                    rec.age = self.env._("%s months", d.years * 12 + d.months)
                else:
                    rec.age = self.env._("%s days", d.days)

    def _age_on(self, day):
        """Age in years, with a fraction, on a day; False when no date of birth is known."""
        self.ensure_one()
        return (day - self.birth_date).days / 365.25 if self.birth_date else False

    @api.onchange("age_years")
    def _inverse_age_years(self):
        for rec in self:
            today = fields.Date.context_today(rec)
            if rec.age_years and (not rec.birth_date or relativedelta(today, rec.birth_date).years != rec.age_years):
                rec.birth_date = today - relativedelta(years=rec.age_years)
                rec.birth_estimated = True

    @api.constrains("birth_date")
    def _check_birth_date(self):
        today = fields.Date.context_today(self)
        for rec in self:
            if rec.birth_date and not 0 <= (today - rec.birth_date).days < 366 * 130:
                raise ValidationError(self.env._("Check the date of birth: it is in the future or too long ago."))

    @api.constrains("no_known_allergies", "allergy_ids")
    def _check_allergies(self):
        for rec in self.sudo():
            if rec.no_known_allergies and rec.allergy_ids:
                raise ValidationError(self.env._(
                    "%s has recorded allergies. Untick \"No Known Allergies\" or archive the allergy entries.", rec.name))

    @api.depends("allergy_ids.name", "allergy_ids.reaction", "allergy_ids.severity", "allergy_ids.active", "no_known_allergies")
    def _compute_allergy(self):
        for rec in self:
            rec.allergy_state = "yes" if rec.allergy_ids else "none" if rec.no_known_allergies else "unknown"
            rec.allergy_summary = ", ".join(
                "%s (%s)" % (a.name, a.reaction) if a.reaction else a.name or "" for a in rec.allergy_ids)

    @api.depends("name", "phone", "birth_date")
    def _compute_duplicates(self):
        for rec in self:
            found = self.browse()
            if rec.name and (rec.phone or rec.birth_date):
                same = [("name", "=ilike", rec.name.strip())]
                match = ([("phone", "=", rec.phone)] if rec.phone else []) + (
                    [("birth_date", "=", rec.birth_date)] if rec.birth_date else [])
                domain = same + (["|"] if len(match) == 2 else []) + match
                found = self.search(domain + [("id", "!=", rec._origin.id), ("company_id", "=", rec.company_id.id)], limit=5)
            rec.duplicate_ids = found
            rec.duplicate_names = ", ".join(found.mapped("display_name"))

    def _compute_appointment_count(self):
        for rec in self:
            rec.appointment_count = self.env["clinic.appointment"].search_count([("patient_id", "=", rec.id)])

    def _compute_visit_count(self):
        for rec in self:
            rec.visit_count = self.env["clinic.visit"].search_count([("patient_id", "=", rec.id), ("state", "!=", "cancelled")])

    def _compute_lab_count(self):
        for rec in self:
            rec.lab_count = self.env["clinic.lab.order"].search_count([("patient_id", "=", rec.id), ("state", "!=", "cancelled")])

    def _compute_charge_total(self):
        for rec in self:
            rec.charge_total = sum(self.env["clinic.charge"].search([
                ("patient_id", "=", rec.id), ("state", "=", "to_invoice")]).mapped("amount"))

    def _clinic_bill_to(self):
        """Contact for invoices. Only billing calls this; it is created late so that Contacts, which every
        internal user can read, holds no list of people who were merely registered."""
        self.ensure_one()
        patient = self.sudo()
        if not patient.partner_id:
            patient.partner_id = self.env["res.partner"].sudo().create({
                "name": patient.name, "phone": patient.phone, "email": patient.email, "street": patient.street,
                "city": patient.city, "zip": patient.zip, "company_id": patient.company_id.id,
            })
        return patient.partner_id

    def _open(self, model, name, **context):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": name, "res_model": model, "view_mode": "list,form",
            "domain": [("patient_id", "=", self.id)],
            "context": dict(default_patient_id=self.id, default_company_id=self.company_id.id, **context),
        }

    def action_appointments(self):
        return self._open("clinic.appointment", self.env._("Appointments"))

    def action_visits(self):
        return self._open("clinic.visit", self.env._("Visits"))

    def action_lab_orders(self):
        return self._open("clinic.lab.order", self.env._("Lab Orders"))

    def action_charges(self):
        return self._open("clinic.charge", self.env._("Charges"))

    def action_find_slot(self):
        self.ensure_one()
        return self.env["clinic.slot.wizard"]._open_for(patient=self)

    def action_walk_in(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": self.env._("Walk-in"), "res_model": "clinic.appointment",
            "view_mode": "form", "context": {"default_patient_id": self.id, "default_kind": "walk_in",
                                             "default_company_id": self.company_id.id},
        }

    def action_invoice(self):
        self.ensure_one()
        return self.env["clinic.charge"].search([
            ("patient_id", "=", self.id), ("state", "=", "to_invoice")]).action_create_invoices()


class ClinicAllergy(models.Model):
    _name = "clinic.allergy"
    _description = "Patient Allergy"
    _order = "severity desc, name"

    patient_id = fields.Many2one("clinic.patient", string="Patient", required=True, ondelete="restrict", index=True)
    name = fields.Char(string="Allergic To", required=True)
    reaction = fields.Char()
    severity = fields.Selection([("1", "Mild"), ("2", "Moderate"), ("3", "Severe")], default="2", required=True)
    active = fields.Boolean(default=True, help="Archive an entry that was wrong. It stays in the history.")

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for patient in records.patient_id:
            if patient.sudo().no_known_allergies:
                patient.sudo().no_known_allergies = False
            patient._clinic_log("change", self.env._("Allergy added"))
        return records

    def write(self, vals):
        if "patient_id" in vals and any(r.patient_id.id != vals["patient_id"] for r in self):
            raise ValidationError(self.env._("An allergy can't be moved to another patient."))
        res = super().write(vals)
        for patient in self.patient_id:
            patient._clinic_log("change", self.env._("Allergy changed"))
        return res
