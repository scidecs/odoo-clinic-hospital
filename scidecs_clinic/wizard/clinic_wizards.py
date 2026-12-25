# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.clinic_doctor import to_local
from ..models.compat import check_access


class ClinicSlotWizard(models.TransientModel):
    _name = "clinic.slot.wizard"
    _description = "Find a Free Time"

    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    patient_id = fields.Many2one("clinic.patient", string="Patient", domain="[('company_id', '=', company_id)]")
    doctor_id = fields.Many2one("clinic.doctor", string="Doctor", domain="[('company_id', '=', company_id)]")
    date = fields.Date(string="From", required=True, default=lambda self: self.env.company._clinic_today())
    note = fields.Char(string="Booking Note", help="Reception and billing can read this. Don't write medical details here.")
    line_ids = fields.One2many("clinic.slot.wizard.line", "wizard_id", string="Free Times")
    message = fields.Char(readonly=True)

    @api.model
    def _open_for(self, patient=False, doctor=False, date=False):
        company = (patient or doctor or self.env).company_id if (patient or doctor) else self.env.company
        today = company._clinic_today()
        wizard = self.create({
            "company_id": company.id, "patient_id": patient and patient.id, "date": max(date or today, today),
            "doctor_id": doctor and doctor.id or self.env["clinic.doctor"].search([("company_id", "=", company.id)], limit=1).id})
        return wizard.action_search()

    @api.model
    def action_new(self):
        return self._open_for()

    def action_search(self):
        self.ensure_one()
        self.line_ids.unlink()
        self.message = False
        if self.doctor_id:
            zone = self.company_id._clinic_zone()
            slots = self.doctor_id._free_slots(max(self.date, self.company_id._clinic_today()))
            self.line_ids = [(0, 0, {"start": a, "stop": b, "day": to_local(a, zone).date()}) for a, b in slots]
            if not self.doctor_id.schedule_ids:
                self.message = self.env._("%s has no working hours yet. Add them on the doctor, or book a time by hand.", self.doctor_id.name)
            elif not slots:
                self.message = self.env._("No free time in the 14 days from this date.")
        return {"type": "ir.actions.act_window", "name": self.env._("Find a Free Time"), "res_model": self._name, "res_id": self.id,
                "view_mode": "form", "target": "new"}


class ClinicSlotWizardLine(models.TransientModel):
    _name = "clinic.slot.wizard.line"
    _description = "Free Time"
    _order = "start"

    wizard_id = fields.Many2one("clinic.slot.wizard", required=True, ondelete="cascade")
    day = fields.Date()
    start = fields.Datetime(string="Time", required=True)
    stop = fields.Datetime(string="Until", required=True)

    def action_book(self):
        self.ensure_one()
        wizard = self.wizard_id
        if not wizard.patient_id:
            raise UserError(self.env._("Choose the patient first."))
        appointment = self.env["clinic.appointment"].create({
            "patient_id": wizard.patient_id.id, "doctor_id": wizard.doctor_id.id, "company_id": wizard.company_id.id,
            "start": self.start, "minutes": (self.stop - self.start) // timedelta(minutes=1), "note": wizard.note,
        })
        return {"type": "ir.actions.act_window", "res_model": "clinic.appointment", "res_id": appointment.id, "view_mode": "form"}


class ClinicTransferWizard(models.TransientModel):
    _name = "clinic.transfer.wizard"
    _description = "Move to Another Bed"

    admission_id = fields.Many2one("clinic.admission", required=True, readonly=True)
    company_id = fields.Many2one(related="admission_id.company_id")
    bed_id = fields.Many2one("clinic.bed", string="New Bed", required=True,
                             domain="[('company_id', '=', company_id), ('state', '=', 'free')]")

    def action_move(self):
        self.ensure_one()
        admission = self.admission_id
        check_access(admission, "write")
        if admission.state != "admitted":
            raise UserError(self.env._("%s is not admitted.", admission.display_name))
        admission._use_bed(self.bed_id)
        admission._clinic_log("change", self.env._("Bed: %s", self.bed_id.display_name))
        return {"type": "ir.actions.act_window_close"}
