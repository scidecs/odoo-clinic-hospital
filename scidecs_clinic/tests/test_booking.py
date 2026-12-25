# -*- coding: utf-8 -*-
from datetime import datetime, timedelta

from freezegun import freeze_time

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import ClinicCommon


@tagged("post_install", "-at_install")
class TestBooking(ClinicCommon):

    def test_double_booking(self):
        self.book(9)
        with self.assertRaises(ValidationError):
            self.book(9.25, self.other_patient)
        self.book(9.5, self.other_patient)  # back to back is fine
        moved = self.book(11)
        with self.assertRaises(ValidationError):
            moved.start = self.at(9.5)

    def test_cancelled_time_is_free_again(self):
        first = self.book(9)
        first.action_cancel()
        self.book(9, self.other_patient)
        no_show = self.book(10)
        no_show.action_no_show()
        self.book(10, self.other_patient)

    def test_working_hours_and_days_off(self):
        with self.assertRaises(ValidationError):
            self.book(8)
        with self.assertRaises(ValidationError):
            self.book(11.75)  # would end after 12
        self.env["clinic.doctor.leave"].create({"doctor_id": self.doctor.id, "date_from": self.at(10), "date_to": self.at(11)})
        with self.assertRaises(ValidationError):
            self.book(10.5)
        self.book(11)
        with self.assertRaises(ValidationError):
            self.doctor.schedule_ids = [(0, 0, {"weekday": "0", "hour_from": 11, "hour_to": 14})]

    def test_free_times(self):
        self.book(9)
        self.env["clinic.doctor.leave"].create({"doctor_id": self.doctor.id, "date_from": self.at(10), "date_to": self.at(11)})
        slots = self.doctor._free_slots(self.tomorrow, days=1)
        self.assertEqual([s[0] for s in slots], [self.at(9.5), self.at(11), self.at(11.5)])

    def test_wizard_books_as_reception(self):
        wizard_model = self.model("reception", "clinic.slot.wizard")
        action = wizard_model._open_for(patient=self.as_("reception", self.patient), doctor=self.as_("reception", self.doctor),
                                        date=self.tomorrow)
        wizard = wizard_model.browse(action["res_id"])
        self.assertEqual(wizard.line_ids[0].start, self.at(9))
        appointment = self.model("reception", "clinic.appointment").browse(wizard.line_ids[0].action_book()["res_id"])
        self.assertEqual((appointment.start, appointment.minutes, appointment.state), (self.at(9), 30, "booked"))
        with self.assertRaises(ValidationError):
            wizard.line_ids[0].action_book()  # the same time twice

    def test_empty_database_wizard(self):
        self.env["clinic.doctor"].search([]).active = False
        wizard = self.env["clinic.slot.wizard"].browse(self.env["clinic.slot.wizard"].action_new()["res_id"])
        self.assertFalse(wizard.line_ids)

    def test_tokens_and_queue(self):
        first = self.walk_in()
        second = self.walk_in(self.other_patient)
        self.assertEqual((first.token, second.token), ("A-001", "A-002"))
        self.assertEqual((first.ahead, second.ahead), (0, 1))
        second.urgent = True
        (first | second).invalidate_recordset(["ahead"])
        self.assertEqual((first.ahead, second.ahead), (1, 0))
        with self.assertRaises(UserError):
            first.action_arrive()
        with self.assertRaises(UserError):
            self.book(9).action_arrive()  # booked for tomorrow

    def test_token_day_uses_clinic_time_zone(self):
        with freeze_time(datetime(2027, 3, 1, 19, 0)):  # 00:30 on 2 March in India
            appointment = self.walk_in(start=datetime(2027, 3, 1, 19, 0))
            self.assertEqual(str(appointment.queue_date), "2027-03-02")

    def test_fee_and_followup(self):
        visit = self.open_visit()
        appointment = visit.sudo().appointment_id
        self.assertEqual((appointment.fee_charged, appointment.is_followup), (500, False))
        self.fill(visit).action_sign()
        self.assertEqual(appointment.state, "done")
        with freeze_time(datetime.now() + timedelta(days=3)):
            again = self.walk_in()
            self.assertEqual((again.fee_charged, again.is_followup), (100, True))
            self.assertFalse(self.walk_in(self.other_patient).is_followup)
        with freeze_time(datetime.now() + timedelta(days=30)):
            self.assertFalse(self.walk_in().is_followup)

    def test_cancel_after_arrival(self):
        appointment = self.walk_in()
        appointment.action_cancel()
        self.assertEqual(self.charges(appointment).state, "cancelled")
        self.assertEqual(appointment.sudo().visit_id.state, "cancelled")
        busy = self.open_visit()
        busy.complaint = "Pain"
        with self.assertRaises(UserError):
            self.as_("reception", busy.sudo().appointment_id).action_cancel()

    def test_state_and_token_need_the_buttons(self):
        appointment = self.book(9)
        for vals in ({"state": "done"}, {"token": "X-1"}, {"fee_charged": 1}):
            with self.assertRaises(UserError):
                appointment.write(vals)
        with self.assertRaises(UserError):
            self.book(10, state="done")
        arrived = self.walk_in()
        with self.assertRaises(UserError):
            arrived.start = self.at(9)

    def test_bad_input(self):
        with self.assertRaises(ValidationError):
            self.book(9, minutes=-5)
        with self.assertRaises(ValidationError):
            self.doctor.slot_minutes = 0
        with self.assertRaises(ValidationError):
            self.patient.birth_date = self.today + timedelta(days=2)
