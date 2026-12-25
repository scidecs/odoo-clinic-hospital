# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_datetime

from .clinic_doctor import to_local, to_utc
from .compat import check_access, sql_constraints

ACTIVE = ("booked", "arrived", "in_visit")


class ClinicAppointment(models.Model):
    _name = "clinic.appointment"
    _description = "Appointment"
    _inherit = ["clinic.signed.mixin", "mail.thread", "mail.activity.mixin"]
    _order = "start desc, id desc"
    _check_company_auto = True
    _clinic_sequence = ("name", "clinic.appointment")
    _clinic_locked_states = ("done", "cancelled", "no_show")
    _clinic_workflow_fields = ("state", "name", "token_number", "token", "queue_date", "arrived_on", "called_on",
                               "visit_id", "is_followup", "fee_charged")

    name = fields.Char(string="Reference", readonly=True, copy=False)
    patient_id = fields.Many2one("clinic.patient", string="Patient", required=True, ondelete="restrict", index=True,
                                 check_company=True, tracking=True)
    phone = fields.Char(related="patient_id.phone")
    doctor_id = fields.Many2one("clinic.doctor", string="Doctor", required=True, ondelete="restrict", index=True,
                                check_company=True, tracking=True)
    department_id = fields.Many2one(related="doctor_id.department_id", store=True)
    company_id = fields.Many2one("res.company", string="Company", required=True, index=True,
                                 default=lambda self: self.env.company)
    kind = fields.Selection([("booked", "Appointment"), ("walk_in", "Walk-in")], string="Type", default="booked", required=True,
                            help="A walk-in only gets a queue token. It holds no time slot.")
    start = fields.Datetime(string="Time", required=True, default=lambda self: self._default_start(), index=True, tracking=True)
    minutes = fields.Integer(compute="_compute_minutes", store=True, readonly=False)
    stop = fields.Datetime(string="Until", compute="_compute_stop", store=True, index=True)
    note = fields.Char(string="Booking Note", help="Reception and billing can read this. Don't write medical details here.")
    state = fields.Selection(string="Status", selection=[
        ("booked", "Booked"), ("arrived", "Waiting"), ("in_visit", "With Doctor"), ("done", "Done"),
        ("cancelled", "Cancelled"), ("no_show", "No-show"),
    ], default="booked", required=True, readonly=True, copy=False, index=True, tracking=True,
        group_expand="_group_expand_state")

    urgent = fields.Boolean(string="Urgent", help="Goes to the front of the waiting list.")
    queue_date = fields.Date(readonly=True, copy=False, index=True)
    token_number = fields.Integer(readonly=True, copy=False)
    token = fields.Char(readonly=True, copy=False)
    arrived_on = fields.Datetime(string="Arrived", readonly=True, copy=False)
    called_on = fields.Datetime(string="Called", readonly=True, copy=False)
    ahead = fields.Integer(string="Patients Ahead", compute="_compute_ahead")
    visit_id = fields.Many2one("clinic.visit", string="Visit", readonly=True, copy=False, ondelete="restrict",
                               groups="scidecs_clinic.group_clinic_nurse")
    is_followup = fields.Boolean(string="Follow-up", readonly=True, copy=False)
    currency_id = fields.Many2one(related="company_id.currency_id")
    fee_charged = fields.Monetary(string="Fee", readonly=True, copy=False)

    sql_constraints(locals(), ("token_uniq", "unique(doctor_id, queue_date, token_number)", "This token was just given out. Try again."))

    @api.model
    def _default_start(self):
        now = fields.Datetime.now().replace(second=0, microsecond=0)
        return now + timedelta(minutes=(-now.minute) % 15)

    @api.model
    def _group_expand_state(self, values, domain, order=None):
        return ["booked", "arrived", "in_visit", "done"]

    @api.depends("doctor_id")
    def _compute_minutes(self):
        for rec in self:
            rec.minutes = rec.doctor_id.slot_minutes or rec.minutes or 15

    @api.depends("start", "minutes")
    def _compute_stop(self):
        for rec in self:
            rec.stop = rec.start and rec.start + timedelta(minutes=max(rec.minutes, 1))

    @api.depends("name", "patient_id.name", "token")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = " ".join(filter(None, [rec.token, rec.sudo().patient_id.name])) or rec.name or ""

    @api.depends("state", "queue_date", "urgent", "token_number", "doctor_id")
    def _compute_ahead(self):
        for rec in self:
            rec.ahead = 0
            if rec.state == "arrived":
                waiting = self.search([("doctor_id", "=", rec.doctor_id.id), ("queue_date", "=", rec.queue_date),
                                       ("state", "=", "arrived")])
                rec.ahead = len(waiting.filtered(lambda o: o._queue_key() < rec._queue_key()))

    def _queue_key(self):
        self.ensure_one()
        return (not self.urgent, self.token_number)

    # ------------------------------------------------------------------ booking rules
    @api.constrains("doctor_id", "start", "minutes", "kind", "state")
    def _check_booking(self):
        for rec in self:
            if not 1 <= rec.minutes <= 480:
                raise ValidationError(self.env._("An appointment takes between 1 and 480 minutes."))
            if rec.kind != "booked" or rec.state not in ACTIVE:
                continue
            rec.doctor_id._clinic_lock()
            clash = self.sudo().search([
                ("doctor_id", "=", rec.doctor_id.id), ("id", "!=", rec.id), ("kind", "=", "booked"),
                ("state", "in", ACTIVE + ("done",)), ("start", "<", rec.stop), ("stop", ">", rec.start)], limit=1)
            if clash:
                raise ValidationError(self.env._(
                    "%(doctor)s already has an appointment at %(time)s. Choose another time or add a walk-in.",
                    doctor=rec.doctor_id.name, time=rec._when(clash.start)))
            if rec.state != "booked":
                continue
            if rec.doctor_id._off(rec.start, rec.stop):
                raise ValidationError(self.env._("%(doctor)s is off at %(time)s.", doctor=rec.doctor_id.name, time=rec._when(rec.start)))
            if not rec.doctor_id._is_working(rec.start, rec.stop):
                raise ValidationError(self.env._(
                    "%(time)s is outside the working hours of %(doctor)s.", doctor=rec.doctor_id.name, time=rec._when(rec.start)))

    def _when(self, moment):
        return format_datetime(self.env, moment, tz=self.company_id._clinic_zone().key, dt_format="short")

    def write(self, vals):
        if not self.env.su and {"doctor_id", "start", "kind", "minutes"} & set(vals):
            for rec in self:
                changed = [f for f in ("start", "kind", "minutes") if f in vals and rec[f] != self._fields[f].convert_to_record(
                    self._fields[f].convert_to_cache(vals[f], rec), rec)]
                if "doctor_id" in vals and rec.doctor_id.id != vals["doctor_id"]:
                    changed.append("doctor_id")
                if changed and rec.state != "booked":
                    raise UserError(self.env._("%s has arrived: the doctor and time are fixed. Cancel and book again.", rec.display_name))
        return super().write(vals)

    # ------------------------------------------------------------------ fee
    def _previous_visit(self):
        """Last completed visit to the same doctor inside the follow-up period."""
        self.ensure_one()
        days = self.doctor_id.followup_days
        if not days:
            return self.browse()
        zone = self.company_id._clinic_zone()
        since = to_utc(to_local(self.start, zone).date() - timedelta(days=days), 0, zone)
        return self.sudo().search([
            ("patient_id", "=", self.patient_id.id), ("doctor_id", "=", self.doctor_id.id), ("state", "=", "done"),
            ("start", ">=", since), ("start", "<", self.start), ("id", "!=", self.id)], limit=1)

    def _charge_fee(self):
        self.ensure_one()
        followup = bool(self._previous_visit())
        fee = self.doctor_id.followup_fee if followup else self.doctor_id.fee
        self.sudo().write({"is_followup": followup, "fee_charged": fee})
        if fee:
            self.env["clinic.charge"].sudo().create({
                "patient_id": self.patient_id.id, "company_id": self.company_id.id, "kind": "consultation",
                "product_id": self.env.ref("scidecs_clinic.product_consultation").id,
                "name": "%s - %s" % (self.env._("Follow-up consultation") if followup else self.env._("Consultation"),
                                     self.doctor_id.name),
                "quantity": 1, "price_unit": fee, "origin": self.name, "source_model": self._name, "source_id": self.id,
            })

    # ------------------------------------------------------------------ actions
    def _check_state(self, states):
        check_access(self, "write")
        for rec in self:
            if rec.state not in states:
                labels = dict(self._fields["state"]._description_selection(self.env))
                raise UserError(self.env._("%(name)s is already \"%(state)s\".", name=rec.display_name, state=labels[rec.state]))

    def action_arrive(self):
        """Patient is here: give a token, open the visit for the nurse and doctor, and charge the fee."""
        self._check_state(("booked",))
        for rec in self:
            today = rec.company_id._clinic_today()
            day = to_local(rec.start, rec.company_id._clinic_zone()).date()
            if day != today:
                raise UserError(self.env._("%(name)s is booked for %(time)s, not for today. Change the time first.",
                                           name=rec.display_name, time=rec._when(rec.start)))
            rec.doctor_id._clinic_lock()
            last = self.sudo().search([("doctor_id", "=", rec.doctor_id.id), ("queue_date", "=", today)],
                                      order="token_number desc", limit=1)
            number = (last.token_number or 0) + 1
            prefix = rec.doctor_id.code or "T"
            visit = self.env["clinic.visit"].sudo().create({
                "patient_id": rec.patient_id.id, "doctor_id": rec.doctor_id.id, "company_id": rec.company_id.id,
                "appointment_id": rec.id,
            })
            rec.sudo().write({
                "state": "arrived", "arrived_on": fields.Datetime.now(), "queue_date": today, "token_number": number,
                "token": "%s-%03d" % (prefix.upper(), number), "visit_id": visit.id,
            })
            rec._charge_fee()
        return True

    def action_call(self):
        self._check_state(("arrived",))
        self.sudo().write({"called_on": fields.Datetime.now()})
        return True

    def action_start(self):
        """The doctor takes the patient in and lands on the visit."""
        self.ensure_one()
        if not self.env.user.has_group("scidecs_clinic.group_clinic_doctor"):
            raise UserError(self.env._("Only a doctor can start the visit."))
        if self.state != "in_visit":
            self._check_state(("arrived",))
            self.sudo().write({"state": "in_visit", "called_on": self.called_on or fields.Datetime.now()})
        return self.action_open_visit()

    def action_open_visit(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Visit"), "res_model": "clinic.visit",
                "res_id": self.visit_id.id, "view_mode": "form"}

    def action_cancel(self):
        self._check_state(ACTIVE)
        for rec in self:
            visit = rec.sudo().visit_id
            if visit and visit._has_content():
                raise UserError(self.env._(
                    "The visit of %s already has medical entries. The doctor has to complete or cancel it.", rec.display_name))
            visit.write({"state": "cancelled"})
            rec._close("cancelled")
        return True

    def _close(self, state):
        self.sudo().write({"state": state})
        if state in ("cancelled", "no_show"):
            for rec in self:
                self.env["clinic.charge"]._cancel_for(rec)

    def action_no_show(self):
        self._check_state(("booked",))
        self._close("no_show")
        return True

    def action_rebook(self):
        self.ensure_one()
        return self.env["clinic.slot.wizard"]._open_for(patient=self.patient_id, doctor=self.doctor_id)

    def action_print_token(self):
        self.ensure_one()
        return self.env.ref("scidecs_clinic.report_token").report_action(self)
