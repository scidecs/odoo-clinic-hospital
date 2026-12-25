# -*- coding: utf-8 -*-
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, available_timezones

from odoo import api, fields, models
from odoo.exceptions import ValidationError

WEEKDAYS = [("0", "Monday"), ("1", "Tuesday"), ("2", "Wednesday"), ("3", "Thursday"),
            ("4", "Friday"), ("5", "Saturday"), ("6", "Sunday")]


def to_utc(day, hour, zone):
    """Local date and decimal hour (0 to 24) to a naive UTC datetime, as Odoo stores it."""
    minutes = int(round(hour * 60))
    local = datetime.combine(day + timedelta(days=minutes // 1440), time(minutes % 1440 // 60, minutes % 60), tzinfo=zone)
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def to_local(moment, zone):
    return moment.replace(tzinfo=timezone.utc).astimezone(zone)


class ResCompany(models.Model):
    _inherit = "res.company"

    clinic_tz = fields.Selection(
        lambda self: [(z, z) for z in sorted(available_timezones()) if "/" in z or z == "UTC"],
        string="Clinic Time Zone", help="Working hours, queue tokens and bed days use this time zone.")
    clinic_pharmacy_location_id = fields.Many2one(
        "stock.location", string="Pharmacy Stock Location",
        domain="[('usage', '=', 'internal'), ('company_id', 'in', (id, False))]",
        help="Medicines are dispensed from here. Empty: the stock of the first warehouse.")
    clinic_invoice_detail = fields.Selection([
        ("detail", "Name every medicine and test"), ("summary", "One line per kind of service"),
    ], string="Patient Invoices", default="detail", required=True,
        help="Choose the short form to keep names of medicines and tests off invoices, where accounting users see them.")
    clinic_print_footer = fields.Char(string="Text Under Prescriptions", translate=True)

    def _clinic_zone(self):
        self.ensure_one()
        name = self.sudo().clinic_tz or self.sudo().partner_id.tz or self.env.user.tz or "UTC"
        try:
            return ZoneInfo(name)
        except (KeyError, ValueError, OSError):
            return ZoneInfo("UTC")

    def _clinic_today(self):
        return to_local(fields.Datetime.now(), self._clinic_zone()).date()

    def _clinic_location(self):
        """Pharmacy location and the warehouse it belongs to."""
        self.ensure_one()
        Warehouse = self.env["stock.warehouse"].sudo()
        location = self.sudo().clinic_pharmacy_location_id
        warehouse = location.warehouse_id or Warehouse.search([("company_id", "=", self.id)], limit=1)
        return location or warehouse.lot_stock_id, warehouse


class ClinicDepartment(models.Model):
    _name = "clinic.department"
    _description = "Clinic Department"
    _order = "sequence, name"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", string="Company", index=True, help="Empty: shared by all companies.")


class ClinicDoctor(models.Model):
    _name = "clinic.doctor"
    _description = "Doctor"
    _inherit = ["clinic.lock.mixin", "mail.thread"]
    _order = "name"
    _check_company_auto = True

    name = fields.Char(required=True, tracking=True)
    code = fields.Char(string="Token Prefix", size=4, help="Printed before the queue number, for example A-012.")
    active = fields.Boolean(default=True)
    image_128 = fields.Image(string="Photo", max_width=128, max_height=128)
    user_id = fields.Many2one(
        "res.users", string="Odoo User", tracking=True, domain="[('share', '=', False)]",
        help="When set, only this user can sign this doctor's visits and prescriptions.")
    company_id = fields.Many2one("res.company", string="Company", required=True, index=True,
                                 default=lambda self: self.env.company)
    department_id = fields.Many2one("clinic.department", string="Department", check_company=True)
    qualification = fields.Char(help="Printed on prescriptions, for example MBBS, MD.")
    registration_no = fields.Char(string="Registration No.", help="Medical council number, printed on prescriptions.")
    room = fields.Char(string="Room")
    slot_minutes = fields.Integer(string="Minutes per Patient", default=15, required=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    fee = fields.Monetary(string="Consultation Fee", tracking=True)
    followup_fee = fields.Monetary(string="Follow-up Fee", tracking=True)
    followup_days = fields.Integer(string="Follow-up Days", default=7, help="A visit to the same doctor within this many days "
                                   "of the last completed one is charged the follow-up fee. 0: never.")
    schedule_ids = fields.One2many("clinic.doctor.schedule", "doctor_id", string="Working Hours", copy=True)
    leave_ids = fields.One2many("clinic.doctor.leave", "doctor_id", string="Days Off")
    tz_info = fields.Char(string="Time Zone Used", compute="_compute_tz_info")

    @api.depends("company_id.clinic_tz")
    def _compute_tz_info(self):
        for rec in self:
            rec.tz_info = str((rec.company_id or self.env.company)._clinic_zone())

    @api.constrains("slot_minutes", "followup_days", "fee", "followup_fee")
    def _check_numbers(self):
        for rec in self:
            if not 5 <= rec.slot_minutes <= 480:
                raise ValidationError(self.env._("Minutes per patient must be between 5 and 480."))
            if min(rec.followup_days, rec.fee, rec.followup_fee) < 0:
                raise ValidationError(self.env._("Fees and follow-up days can't be negative."))

    @api.model_create_multi
    def create(self, vals_list):
        doctors = super().create(vals_list)
        for company in doctors.company_id.sudo().filtered(lambda c: not c.clinic_tz):
            company.clinic_tz = company._clinic_zone().key  # keep it, whoever books later
        return doctors

    def _off(self, start, stop):
        """Days off of this doctor that touch the period."""
        self.ensure_one()
        return self.env["clinic.doctor.leave"].sudo().search([
            ("doctor_id", "=", self.id), ("date_from", "<", stop), ("date_to", ">", start)], limit=1)

    def _working_periods(self, day):
        """UTC (start, stop) periods of a local date."""
        self.ensure_one()
        zone = self.company_id._clinic_zone()
        lines = self.sudo().schedule_ids.filtered(lambda s: s.weekday == str(day.weekday()))
        return [(to_utc(day, s.hour_from, zone), to_utc(day, s.hour_to, zone)) for s in lines.sorted("hour_from")]

    def _is_working(self, start, stop):
        """True when the whole period is in working hours, or when no working hours were entered."""
        self.ensure_one()
        if not self.sudo().schedule_ids:
            return True
        day = to_local(start, self.company_id._clinic_zone()).date()
        return any(a <= start and stop <= b for a, b in self._working_periods(day))

    def _free_slots(self, day, days=14, limit=40):
        """Next free (start, stop) periods from a local date on."""
        self.ensure_one()
        step = timedelta(minutes=self.slot_minutes)
        now = fields.Datetime.now()
        zone = self.company_id._clinic_zone()
        first, last = to_utc(day, 0, zone), to_utc(day + timedelta(days=days), 0, zone)
        taken = [(a.start, a.stop) for a in self.env["clinic.appointment"].sudo().search([
            ("doctor_id", "=", self.id), ("kind", "=", "booked"), ("state", "in", ("booked", "arrived", "in_visit", "done")),
            ("start", "<", last), ("stop", ">", first)])]
        taken += [(l.date_from, l.date_to) for l in self.env["clinic.doctor.leave"].sudo().search([
            ("doctor_id", "=", self.id), ("date_from", "<", last), ("date_to", ">", first)])]
        slots = []
        for n in range(days):
            for start, end in self._working_periods(day + timedelta(days=n)):
                while start + step <= end:
                    if start >= now and not any(a < start + step and b > start for a, b in taken):
                        slots.append((start, start + step))
                        if len(slots) >= limit:
                            return slots
                    start += step
        return slots


class ClinicDoctorSchedule(models.Model):
    _name = "clinic.doctor.schedule"
    _description = "Doctor Working Hours"
    _order = "weekday, hour_from"

    doctor_id = fields.Many2one("clinic.doctor", required=True, ondelete="cascade", index=True)
    weekday = fields.Selection(WEEKDAYS, string="Day", required=True, default="0")
    hour_from = fields.Float(string="From", required=True, default=9.0)
    hour_to = fields.Float(string="To", required=True, default=13.0)

    @api.constrains("weekday", "hour_from", "hour_to", "doctor_id")
    def _check_hours(self):
        for rec in self:
            if not 0 <= rec.hour_from < rec.hour_to <= 24:
                raise ValidationError(self.env._("Working hours must start before they end, between 00:00 and 24:00."))
            if any(o.weekday == rec.weekday and o.hour_from < rec.hour_to and o.hour_to > rec.hour_from
                   for o in rec.doctor_id.schedule_ids - rec):
                raise ValidationError(self.env._("Two working periods of %s overlap.", rec.doctor_id.name))


class ClinicDoctorLeave(models.Model):
    _name = "clinic.doctor.leave"
    _description = "Doctor Day Off"
    _order = "date_from desc"

    doctor_id = fields.Many2one("clinic.doctor", required=True, ondelete="cascade", index=True)
    date_from = fields.Datetime(string="From", required=True)
    date_to = fields.Datetime(string="To", required=True)
    name = fields.Char(string="Reason")
    booked_count = fields.Integer(string="Bookings to Move", compute="_compute_booked_count", compute_sudo=True)

    @api.depends("doctor_id", "date_from", "date_to")
    def _compute_booked_count(self):
        for rec in self:
            rec.booked_count = rec.doctor_id.ids and rec.date_from and rec.date_to and self.env["clinic.appointment"].search_count([
                ("doctor_id", "=", rec.doctor_id.ids[0]), ("state", "=", "booked"),
                ("start", "<", rec.date_to), ("stop", ">", rec.date_from)]) or 0

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        for rec in self:
            if rec.date_from >= rec.date_to:
                raise ValidationError(self.env._("A day off must end after it starts."))
