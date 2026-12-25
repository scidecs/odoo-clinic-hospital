# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .clinic_doctor import to_local
from .compat import check_access

CLINICAL = "scidecs_clinic.group_clinic_clinical"
CARE = "scidecs_clinic.group_clinic_nurse"


class ClinicWard(models.Model):
    _name = "clinic.ward"
    _description = "Ward"
    _order = "sequence, name"
    _check_company_auto = True

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", string="Company", required=True, index=True, default=lambda self: self.env.company)
    bed_ids = fields.One2many("clinic.bed", "ward_id", string="Beds")
    bed_count = fields.Integer(compute="_compute_bed_count", string="Number of Beds")

    @api.depends("bed_ids")
    def _compute_bed_count(self):
        for rec in self:
            rec.bed_count = len(rec.bed_ids)


class ClinicBed(models.Model):
    _name = "clinic.bed"
    _description = "Bed"
    _inherit = "clinic.lock.mixin"
    _order = "ward_id, sequence, name"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    ward_id = fields.Many2one("clinic.ward", string="Ward", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="ward_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    rate = fields.Monetary(string="Rate per Day")
    out_of_use = fields.Boolean(string="Out of Use", help="Cleaning or repair: nobody can be admitted to this bed.")
    stay_ids = fields.One2many("clinic.bed.stay", "bed_id")
    admission_id = fields.Many2one("clinic.admission", string="Admission", compute="_compute_admission")
    patient_name = fields.Char(string="Patient", compute="_compute_admission")
    state = fields.Selection(string="Status", selection=[("free", "Free"), ("taken", "Taken"), ("out", "Out of Use")], compute="_compute_state", store=True)

    @api.depends("stay_ids.date_to", "stay_ids.bed_id", "out_of_use")
    def _compute_state(self):
        for rec in self:
            taken = rec.sudo().stay_ids.filtered(lambda s: not s.date_to)
            rec.state = "taken" if taken else "out" if rec.out_of_use else "free"

    @api.depends("stay_ids.date_to")
    def _compute_admission(self):
        for rec in self:
            stay = rec.stay_ids.filtered(lambda s: not s.date_to)[:1]
            rec.admission_id = stay.admission_id
            rec.patient_name = stay.admission_id.patient_id.name

    @api.depends("name", "ward_id.name")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = "%s / %s" % (rec.ward_id.name, rec.name) if rec.ward_id else rec.name or ""

    @api.constrains("rate")
    def _check_rate(self):
        if any(rec.rate < 0 for rec in self):
            raise ValidationError(self.env._("A bed rate can't be negative."))

    @api.constrains("active", "out_of_use")
    def _check_empty(self):
        for rec in self:
            if (not rec.active or rec.out_of_use) and rec.sudo().stay_ids.filtered(lambda s: not s.date_to):
                raise ValidationError(self.env._("%s has a patient. Move the patient first.", rec.display_name))

    def action_open_admission(self):
        self.ensure_one()
        if not self.admission_id:
            return False
        return {"type": "ir.actions.act_window", "res_model": "clinic.admission", "res_id": self.admission_id.id, "view_mode": "form"}


class ClinicAdmission(models.Model):
    _name = "clinic.admission"
    _description = "Admission"
    _inherit = ["clinic.signed.mixin", "mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _check_company_auto = True
    _clinic_sequence = ("name", "clinic.admission")
    _clinic_locked_states = ("discharged", "cancelled")
    _clinic_workflow_fields = ("state", "name", "admitted_on", "discharged_on", "signed_by_id", "signed_on", "stay_ids")

    name = fields.Char(string="Admission No.", readonly=True, copy=False)
    patient_id = fields.Many2one("clinic.patient", string="Patient", required=True, ondelete="restrict", index=True, check_company=True)
    doctor_id = fields.Many2one("clinic.doctor", string="Doctor in Charge", required=True, ondelete="restrict", index=True,
                                check_company=True, tracking=True, default=lambda self: self.env["clinic.visit"]._default_doctor())
    company_id = fields.Many2one("res.company", string="Company", required=True, index=True, default=lambda self: self.env.company)
    first_bed_id = fields.Many2one("clinic.bed", string="Bed for Admission", ondelete="restrict", check_company=True,
                                   domain="[('company_id', '=', company_id), ('state', '=', 'free')]")
    bed_id = fields.Many2one("clinic.bed", string="Bed", compute="_compute_bed_id", store=True)
    state = fields.Selection(string="Status", selection=[("draft", "Draft"), ("admitted", "Admitted"), ("discharged", "Discharged"), ("cancelled", "Cancelled")],
                             default="draft", required=True, readonly=True, copy=False, index=True, tracking=True)
    admitted_on = fields.Datetime(string="Admitted", readonly=True, copy=False)
    discharged_on = fields.Datetime(string="Discharged", readonly=True, copy=False)
    signed_by_id = fields.Many2one("res.users", string="Discharged By", readonly=True, copy=False)
    signed_on = fields.Datetime(readonly=True, copy=False)
    stay_ids = fields.One2many("clinic.bed.stay", "admission_id", string="Beds Used")
    age = fields.Char(related="patient_id.age")
    sex = fields.Selection(related="patient_id.sex")
    guardian = fields.Char(related="patient_id.guardian")
    guardian_phone = fields.Char(related="patient_id.guardian_phone")

    allergy_state = fields.Selection(related="patient_id.allergy_state", groups=CLINICAL)
    allergy_summary = fields.Char(related="patient_id.allergy_summary", groups=CLINICAL)
    reason = fields.Text(string="Reason for Admission", groups=CARE)
    diagnosis_ids = fields.One2many("clinic.visit.diagnosis", "admission_id", string="Diagnoses", groups=CARE)
    vital_ids = fields.One2many("clinic.vitals", "admission_id", string="Vital Signs", groups=CARE)
    note_ids = fields.One2many("clinic.note", "admission_id", string="Progress Notes", groups=CARE)
    prescription_ids = fields.One2many("clinic.prescription", "admission_id", string="Prescriptions", groups=CARE)
    lab_order_ids = fields.One2many("clinic.lab.order", "admission_id", string="Lab Orders", groups=CARE)
    course = fields.Text(string="Course in Hospital", groups=CARE)
    condition = fields.Text(string="Condition at Discharge", groups=CARE)
    advice = fields.Text(string="Advice at Discharge", groups=CARE)
    followup_date = fields.Date(string="Come Back On", groups=CARE)

    def init(self):
        """The database itself refuses a second open admission of one patient."""
        self.env.cr.execute("CREATE UNIQUE INDEX IF NOT EXISTS clinic_admission_one_open "
                            "ON clinic_admission (patient_id) WHERE state = 'admitted'")

    @api.depends("name", "patient_id.name")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = "%s - %s" % (rec.name, rec.patient_id.name) if rec.name else rec.patient_id.name or ""

    @api.depends("stay_ids.date_to", "stay_ids.bed_id")
    def _compute_bed_id(self):
        for rec in self:
            rec.bed_id = rec.stay_ids.filtered(lambda s: not s.date_to)[:1].bed_id

    def write(self, vals):
        doctor_only = {"diagnosis_ids", "course", "condition", "advice", "followup_date"} & set(vals)
        if doctor_only and not self.env.su and not self.env.user.has_group("scidecs_clinic.group_clinic_doctor"):
            raise UserError(self.env._("Only a doctor can fill in: %s.", ", ".join(
                self._fields[n]._description_string(self.env) for n in sorted(doctor_only))))
        return super().write(vals)

    def _use_bed(self, bed):
        """End the current stay and start one in another bed."""
        self.ensure_one()
        now = fields.Datetime.now()
        bed._clinic_lock()
        self._clinic_lock()
        if bed.company_id != self.company_id:
            raise UserError(self.env._("%s belongs to another company.", bed.display_name))
        if not bed.active or bed.out_of_use:
            raise UserError(self.env._("%s is out of use.", bed.display_name))
        if self.env["clinic.bed.stay"].sudo().search_count([("bed_id", "=", bed.id), ("date_to", "=", False)], limit=1):
            raise UserError(self.env._("%s is already taken.", bed.display_name))
        self.sudo().stay_ids.filtered(lambda s: not s.date_to).write({"date_to": now})
        self.env["clinic.bed.stay"].sudo().create({"admission_id": self.id, "bed_id": bed.id, "date_from": now, "rate": bed.rate})

    def action_admit(self):
        self.ensure_one()
        check_access(self, "write")
        if self.state != "draft":
            raise UserError(self.env._("%s is not a draft.", self.display_name))
        if not self.first_bed_id:
            raise UserError(self.env._("Choose a bed first."))
        if not self.reason:
            raise UserError(self.env._("Write the reason for admission first."))
        self.patient_id._clinic_lock()
        other = self.sudo().search([("patient_id", "=", self.patient_id.id), ("state", "=", "admitted")], limit=1)
        if other:
            raise UserError(self.env._("%(patient)s is already admitted (%(number)s).", patient=self.patient_id.name, number=other.name))
        self._use_bed(self.first_bed_id)
        self.sudo().write({"state": "admitted", "admitted_on": fields.Datetime.now()})
        return True

    def action_transfer(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Move to Another Bed"), "res_model": "clinic.transfer.wizard",
                "view_mode": "form", "target": "new", "context": {"default_admission_id": self.id}}

    def _bed_days(self):
        """{stay: days}. A day is a night spent in the bed; a stay without a night counts as one day in the last bed."""
        self.ensure_one()
        zone = self.company_id._clinic_zone()
        days = {}
        for stay in self.sudo().stay_ids.sorted("id"):
            first = to_local(stay.date_from, zone).date()
            last = to_local(stay.date_to or fields.Datetime.now(), zone).date()
            days[stay] = (last - first) // timedelta(days=1)
        if days and not sum(days.values()):
            days[list(days)[-1]] = 1
        return days

    def action_discharge(self):
        self.ensure_one()
        self._check_signer()
        if self.state != "admitted":
            raise UserError(self.env._("%s is not admitted.", self.display_name))
        if not self.diagnosis_ids or not self.course or not self.advice:
            raise UserError(self.env._("Fill in the diagnosis, the course in hospital and the advice before discharge."))
        open_labs = self.lab_order_ids.filtered(lambda o: o.state in ("ordered", "sampled"))
        if open_labs:
            raise UserError(self.env._("Lab orders are still open: %s. Wait for the results or cancel them.", ", ".join(open_labs.mapped("name"))))
        self._clinic_lock()
        self.prescription_ids.filtered(lambda p: p.state == "draft").action_sign()
        now = fields.Datetime.now()
        self.sudo().stay_ids.filtered(lambda s: not s.date_to).write({"date_to": now})
        for stay, days in self._bed_days().items():
            if days and stay.rate:
                self.env["clinic.charge"].sudo().create({
                    "patient_id": self.patient_id.id, "company_id": self.company_id.id, "kind": "bed",
                    "product_id": self.env.ref("scidecs_clinic.product_bed_day").id, "name": stay.bed_id.display_name,
                    "quantity": days, "price_unit": stay.rate, "origin": self.name, "source_model": self._name, "source_id": self.id,
                })
        self.sudo().write({"state": "discharged", "discharged_on": now, "signed_by_id": self.env.uid, "signed_on": now})
        self._clinic_log("sign")
        return True

    def action_cancel(self):
        self.ensure_one()
        check_access(self, "write")
        if self.state != "draft":
            raise UserError(self.env._("An admitted patient can only be discharged."))
        if self.prescription_ids.filtered(lambda p: p.state == "signed") or self.lab_order_ids.filtered(
                lambda o: o.state not in ("draft", "cancelled")):
            raise UserError(self.env._("%s has signed prescriptions or lab orders. Cancel those first.", self.display_name))
        self.sudo().write({"state": "cancelled"})
        self._clinic_log("cancel")
        return True

    def _new(self, model, name, **context):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": name, "res_model": model, "view_mode": "form", "target": "new",
            "context": dict(default_admission_id=self.id, default_patient_id=self.patient_id.id,
                            default_doctor_id=self.doctor_id.id, default_company_id=self.company_id.id, **context),
        }

    def action_new_prescription(self):
        return self._new("clinic.prescription", self.env._("Prescription"))

    def action_new_lab_order(self):
        return self._new("clinic.lab.order", self.env._("Lab Order"))

    def action_add_note(self):
        self.ensure_one()
        return self.env["clinic.note"]._open_for(admission=self)

    def action_print(self):
        self.ensure_one()
        return self.env.ref("scidecs_clinic.report_discharge").report_action(self)


class ClinicBedStay(models.Model):
    _name = "clinic.bed.stay"
    _description = "Stay in a Bed"
    _order = "id desc"

    admission_id = fields.Many2one("clinic.admission", string="Admission", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="admission_id.company_id", store=True, index=True)
    bed_id = fields.Many2one("clinic.bed", string="Bed", required=True, ondelete="restrict", index=True)
    date_from = fields.Datetime(string="From", required=True)
    date_to = fields.Datetime(string="To")
    currency_id = fields.Many2one(related="company_id.currency_id")
    rate = fields.Monetary(string="Rate per Day")

    def init(self):
        """The database itself refuses two patients in one bed."""
        self.env.cr.execute("CREATE UNIQUE INDEX IF NOT EXISTS clinic_bed_stay_one_open "
                            "ON clinic_bed_stay (bed_id) WHERE date_to IS NULL")
