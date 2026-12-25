# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_round


class ClinicDiagnosis(models.Model):
    _name = "clinic.diagnosis"
    _description = "Diagnosis"
    _order = "code, name"
    _rec_names_search = ["code", "name"]

    code = fields.Char(index=True)
    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)

    @api.depends("code", "name")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = "[%s] %s" % (rec.code, rec.name) if rec.code else rec.name or ""


class ClinicVisit(models.Model):
    _name = "clinic.visit"
    _description = "Visit"
    _inherit = ["clinic.signed.mixin", "mail.thread", "mail.activity.mixin"]
    _order = "date desc, id desc"
    _check_company_auto = True
    _clinic_sequence = ("name", "clinic.visit")
    _clinic_locked_states = ("signed", "cancelled")
    _clinic_workflow_fields = ("state", "name", "signed_by_id", "signed_on", "appointment_id")
    # What a nurse may fill in on a visit; the rest is for doctors.
    _clinic_nurse_fields = ("complaint", "vital_ids")

    name = fields.Char(string="Visit No.", readonly=True, copy=False)
    patient_id = fields.Many2one("clinic.patient", string="Patient", required=True, ondelete="restrict", index=True,
                                 check_company=True)
    doctor_id = fields.Many2one("clinic.doctor", string="Doctor", required=True, ondelete="restrict", index=True,
                                check_company=True, tracking=True, default=lambda self: self._default_doctor())
    department_id = fields.Many2one(related="doctor_id.department_id", store=True)
    company_id = fields.Many2one("res.company", string="Company", required=True, index=True,
                                 default=lambda self: self.env.company)
    appointment_id = fields.Many2one("clinic.appointment", readonly=True, copy=False, ondelete="restrict")
    token = fields.Char(related="appointment_id.token")
    date = fields.Datetime(required=True, default=fields.Datetime.now)
    state = fields.Selection(string="Status", selection=[("open", "Open"), ("signed", "Signed"), ("cancelled", "Cancelled")],
                             default="open", required=True, readonly=True, copy=False, index=True, tracking=True)
    signed_by_id = fields.Many2one("res.users", string="Signed By", readonly=True, copy=False)
    signed_on = fields.Datetime(readonly=True, copy=False)

    age = fields.Char(related="patient_id.age")
    sex = fields.Selection(related="patient_id.sex")
    blood_group = fields.Selection(related="patient_id.blood_group")
    allergy_state = fields.Selection(related="patient_id.allergy_state")
    allergy_summary = fields.Char(related="patient_id.allergy_summary")
    medical_history = fields.Text(related="patient_id.medical_history")

    complaint = fields.Text(string="Complaint")
    history = fields.Text(string="History")
    examination = fields.Text(string="Examination")
    assessment = fields.Text(string="Assessment")
    plan = fields.Text(string="Plan and Advice")
    followup_date = fields.Date(string="Come Back On")
    vital_ids = fields.One2many("clinic.vitals", "visit_id", string="Vital Signs")
    diagnosis_ids = fields.One2many("clinic.visit.diagnosis", "visit_id", string="Diagnoses")
    prescription_ids = fields.One2many("clinic.prescription", "visit_id", string="Prescriptions")
    lab_order_ids = fields.One2many("clinic.lab.order", "visit_id", string="Lab Orders")
    note_ids = fields.One2many("clinic.note", "visit_id", string="Notes")

    @api.model
    def _default_doctor(self):
        return self.env["clinic.doctor"].search([
            ("user_id", "=", self.env.uid), ("company_id", "=", self.env.company.id)], limit=1)

    @api.depends("name", "patient_id.name")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = "%s - %s" % (rec.name, rec.patient_id.name) if rec.name else rec.patient_id.name or ""

    def write(self, vals):
        if not self.env.su and not self.env.user.has_group("scidecs_clinic.group_clinic_doctor"):
            other = [n for n in vals if n in self._fields and n not in self._clinic_nurse_fields
                     and not n.startswith(("message_", "activity_"))]
            if other:
                raise UserError(self.env._(
                    "Only a doctor can fill in: %s.", ", ".join(self._fields[n]._description_string(self.env) for n in other)))
        return super().write(vals)

    def _has_content(self):
        self.ensure_one()
        texts = ("complaint", "history", "examination", "assessment", "plan")
        lines = ("vital_ids", "diagnosis_ids", "prescription_ids", "lab_order_ids", "note_ids")
        return any(self[f] for f in texts) or any(self[f] for f in lines)

    def action_sign(self):
        self._check_signer()
        for rec in self:
            if rec.state != "open":
                raise UserError(self.env._("%s is not open.", rec.display_name))
            if not rec.complaint and not rec.examination:
                raise UserError(self.env._("Write at least the complaint or the examination before signing."))
            if not rec.diagnosis_ids and not rec.assessment:
                raise UserError(self.env._("Add a diagnosis or an assessment before signing."))
            rec.prescription_ids.filtered(lambda p: p.state == "draft").action_sign()
            rec.sudo().write({"state": "signed", "signed_by_id": self.env.uid, "signed_on": fields.Datetime.now()})
            rec._clinic_log("sign")
            appointment = rec.sudo().appointment_id
            if appointment.state in ("arrived", "in_visit"):
                appointment.write({"state": "done"})
        return True

    def action_cancel(self):
        self._check_signer()
        for rec in self:
            if rec.state != "open":
                raise UserError(self.env._("%s is not open.", rec.display_name))
            if rec.prescription_ids.filtered(lambda p: p.state == "signed") or rec.lab_order_ids.filtered(
                    lambda o: o.state not in ("draft", "cancelled")):
                raise UserError(self.env._("%s has signed prescriptions or lab orders. Cancel those first.", rec.display_name))
            rec.sudo().prescription_ids.filtered(lambda p: p.state == "draft").write({"state": "cancelled"})
            rec.sudo().lab_order_ids.filtered(lambda o: o.state == "draft").write({"state": "cancelled"})
            rec.sudo().write({"state": "cancelled"})
            rec._clinic_log("cancel")
            if rec.sudo().appointment_id.state in ("arrived", "in_visit"):
                rec.appointment_id._close("cancelled")
        return True

    def _new(self, model, name):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": name, "res_model": model, "view_mode": "form", "target": "new",
            "context": {"default_visit_id": self.id, "default_patient_id": self.patient_id.id,
                        "default_doctor_id": self.doctor_id.id, "default_company_id": self.company_id.id},
        }

    def action_new_prescription(self):
        return self._new("clinic.prescription", self.env._("Prescription"))

    def action_new_lab_order(self):
        return self._new("clinic.lab.order", self.env._("Lab Order"))

    def action_book_followup(self):
        self.ensure_one()
        return self.env["clinic.slot.wizard"]._open_for(patient=self.patient_id, doctor=self.doctor_id, date=self.followup_date)

    def action_add_note(self):
        self.ensure_one()
        return self.env["clinic.note"]._open_for(visit=self)

    def action_print(self):
        self.ensure_one()
        return self.env.ref("scidecs_clinic.report_visit").report_action(self)


class ClinicVisitDiagnosis(models.Model):
    _name = "clinic.visit.diagnosis"
    _description = "Diagnosis Entry"
    _inherit = "clinic.child.mixin"
    _order = "sequence, id"
    _clinic_parents = ("visit_id", "admission_id")

    visit_id = fields.Many2one("clinic.visit", ondelete="restrict", index=True)
    admission_id = fields.Many2one("clinic.admission", ondelete="restrict", index=True)
    sequence = fields.Integer(default=10)
    diagnosis_id = fields.Many2one("clinic.diagnosis", string="From List", ondelete="restrict")
    name = fields.Char(string="Diagnosis", compute="_compute_name", store=True, precompute=True, readonly=False,
                       required=True)
    certainty = fields.Selection([("suspected", "Suspected"), ("confirmed", "Confirmed")], default="suspected", required=True)

    @api.depends("diagnosis_id")
    def _compute_name(self):
        for rec in self:
            rec.name = rec.diagnosis_id.display_name if rec.diagnosis_id else rec.name


class ClinicVitals(models.Model):
    _name = "clinic.vitals"
    _description = "Vital Signs"
    _inherit = "clinic.child.mixin"
    _order = "date desc, id desc"
    _clinic_parents = ("visit_id", "admission_id")

    visit_id = fields.Many2one("clinic.visit", ondelete="restrict", index=True)
    admission_id = fields.Many2one("clinic.admission", ondelete="restrict", index=True)
    date = fields.Datetime(string="Time", required=True, default=fields.Datetime.now)
    user_id = fields.Many2one("res.users", string="Taken By", readonly=True, default=lambda self: self.env.user)
    temperature = fields.Float(string="Temp. °C", digits=(4, 1))
    pulse = fields.Integer(string="Pulse /min")
    respiration = fields.Integer(string="Resp. /min")
    bp_systolic = fields.Integer(string="BP Systolic")
    bp_diastolic = fields.Integer(string="BP Diastolic")
    spo2 = fields.Integer(string="SpO2 %")
    height = fields.Float(string="Height cm", digits=(5, 1))
    weight = fields.Float(string="Weight kg", digits=(6, 2))
    bmi = fields.Float(string="BMI", compute="_compute_bmi", digits=(4, 1), store=True)

    # Limits that only catch typing errors, such as Fahrenheit in the Celsius box. They say nothing about health.
    _clinic_possible = {
        "temperature": (20, 46), "pulse": (10, 400), "respiration": (1, 150), "bp_systolic": (20, 350),
        "bp_diastolic": (10, 250), "spo2": (10, 100), "height": (20, 260), "weight": (0.2, 600),
    }

    @api.depends("height", "weight")
    def _compute_bmi(self):
        for rec in self:
            rec.bmi = float_round(rec.weight / (rec.height / 100) ** 2, precision_digits=1) if rec.height and rec.weight else 0

    @api.constrains(*_clinic_possible)
    def _check_possible(self):
        for rec in self:
            for name, (low, high) in self._clinic_possible.items():
                if rec[name] and not low <= rec[name] <= high:
                    raise ValidationError(self.env._(
                        "%(field)s: %(value)s can't be right. Enter a value from %(low)s to %(high)s.",
                        field=self._fields[name]._description_string(self.env), value=rec[name], low=low, high=high))
            if rec.bp_systolic and rec.bp_diastolic and rec.bp_diastolic >= rec.bp_systolic:
                raise ValidationError(self.env._("Diastolic blood pressure must be lower than systolic."))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                vals["user_id"] = self.env.uid
        return super().create(vals_list)


class ClinicNote(models.Model):
    _name = "clinic.note"
    _description = "Clinical Note"
    _order = "date desc, id desc"

    visit_id = fields.Many2one("clinic.visit", ondelete="restrict", index=True)
    admission_id = fields.Many2one("clinic.admission", ondelete="restrict", index=True)
    date = fields.Datetime(string="Time", readonly=True, default=fields.Datetime.now)
    user_id = fields.Many2one("res.users", string="Written By", readonly=True, default=lambda self: self.env.user)
    text = fields.Text(string="Note", required=True)

    @api.model_create_multi
    def create(self, vals_list):
        """Notes can be added even after signing, always under the real author and time, and never edited."""
        if not self.env.su:
            for vals in vals_list:
                vals.update(user_id=self.env.uid, date=fields.Datetime.now())
        records = super().create(vals_list)
        for rec in records:
            for parent in (rec.visit_id, rec.admission_id):
                if parent:
                    parent._clinic_log("change", self.env._("Note added"))
        return records

    @api.model
    def _open_for(self, visit=False, admission=False):
        return {
            "type": "ir.actions.act_window", "name": self.env._("Add a Note"), "res_model": "clinic.note", "view_mode": "form",
            "target": "new", "context": {"default_visit_id": visit and visit.id, "default_admission_id": admission and admission.id},
        }

    def write(self, vals):
        if not self.env.su:
            raise UserError(self.env._("Notes can't be edited. Add another note to correct this one."))
        return super().write(vals)
