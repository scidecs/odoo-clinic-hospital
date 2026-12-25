# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, tagged

from .common import ClinicCommon

CLINICAL = ("clinic.visit", "clinic.vitals", "clinic.note", "clinic.visit.diagnosis", "clinic.prescription",
            "clinic.prescription.line", "clinic.dispense", "clinic.dispense.line", "clinic.lab.order", "clinic.lab.result", "clinic.allergy")


@tagged("post_install", "-at_install")
class TestAccess(ClinicCommon):

    def test_who_reads_medical_records(self):
        self.fill(self.open_visit())
        for role in ("reception", "billing", "manager", "outsider"):
            for name in CLINICAL:
                with self.subTest(role=role, model=name), self.assertRaises(AccessError):
                    self.model(role, name).search([])
        for name in ("clinic.patient", "clinic.appointment", "clinic.charge", "clinic.admission", "clinic.access.log"):
            with self.assertRaises(AccessError):
                self.model("outsider", name).search([])
        for role, name in (("pharmacist", "clinic.visit"), ("lab", "clinic.visit"), ("lab", "clinic.prescription"),
                           ("pharmacist", "clinic.lab.order"), ("doctor", "clinic.access.log"), ("nurse", "clinic.charge"),
                           ("reception", "clinic.charge")):
            with self.subTest(role=role, model=name), self.assertRaises(AccessError):
                self.model(role, name).search([])

    def test_reception_sees_no_clinical_fields(self):
        self.env["clinic.allergy"].create({"patient_id": self.patient.id, "name": "Penicillin"})
        appointment = self.walk_in()
        patient = self.as_("reception", self.patient)
        self.assertTrue(patient.read(["name", "phone", "age"]))
        for name in ("allergy_ids", "allergy_summary", "blood_group", "medical_history", "visit_ids"):
            self.assertNotIn(name, patient.fields_get())
            with self.assertRaises(AccessError):
                patient.read([name])
            with self.assertRaises(AccessError):
                patient.search([(name, "!=", False)])
        with self.assertRaises(AccessError):
            self.model("reception", "clinic.appointment").search([("patient_id.allergy_ids", "!=", False)])
        self.assertNotIn("visit_id", self.as_("reception", appointment).fields_get())
        for name in ("reason", "note_ids", "course", "allergy_summary"):
            self.assertNotIn(name, self.model("reception", "clinic.admission").fields_get())
        arch = self.model("reception", "clinic.patient").get_view(view_type="form")["arch"]
        self.assertNotIn("allergy", arch)

    def test_administrator_opens_doctor_with_days_off(self):
        appointment = self.book()
        leave = self.env["clinic.doctor.leave"].create({
            "doctor_id": self.doctor.id, "date_from": appointment.start, "date_to": appointment.stop})
        self.env.invalidate_all()
        seen = self.as_("manager", leave).read(["booked_count"])
        self.assertEqual(seen[0]["booked_count"], 1)

    def test_nothing_is_deleted(self):
        visit = self.open_visit()
        for record in (visit, visit.sudo().appointment_id, self.patient):
            for role in ("doctor", "manager"):
                with self.assertRaises(UserError):  # an AccessError is one too
                    self.as_(role, record.sudo(False)).unlink()

    def test_signed_files_stay(self):
        visit = self.fill(self.open_visit())
        att = self.env["ir.attachment"].with_user(self.users["doctor"]).create({
            "name": "xray.txt", "raw": b"x", "res_model": "clinic.visit", "res_id": visit.id})
        visit.action_sign()
        with self.assertRaises(UserError):
            att.unlink()

    def test_access_log(self):
        visit = self.fill(self.open_visit())
        Log = self.env["clinic.access.log"]
        opened = [("kind", "=", "open"), ("res_model", "=", "clinic.visit"), ("res_id", "=", visit.id), ("user_id", "=", self.users["nurse"].id)]
        nurse = self.as_("nurse", visit)
        nurse.web_read({"name": {}, "patient_id": {"fields": {"display_name": {}}}})
        self.assertFalse(Log.search(opened), "A list is not an opened record")
        for _i in range(2):
            nurse.web_read({"name": {}, "clinic_opened": {}})
        self.assertEqual(Log.search_count(opened), 1, "Reloading within minutes is one opening")
        self.assertEqual(Log.search(opened).patient_id, self.patient)
        nurse.complaint = "Fever since Monday"
        change = Log.search([("kind", "=", "change"), ("res_model", "=", "clinic.visit"), ("user_id", "=", self.users["nurse"].id)], limit=1)
        self.assertIn("Complaint", change.detail)
        self.assertNotIn("Monday", change.detail, "The log names the field, not its content")
        entry = self.as_("manager", change)
        self.assertTrue(entry.read(["detail"]))
        for action in (lambda: entry.write({"detail": "x"}), lambda: entry.unlink(), lambda: entry.create({"kind": "open", "user_id": 1})):
            with self.assertRaises(AccessError):
                action()

    def test_companies_are_separate(self):
        visit = self.fill(self.open_visit())
        visit.vital_ids = [(0, 0, {"pulse": 70})]
        self.env["clinic.allergy"].create({"patient_id": self.patient.id, "name": "Dust"})
        other = self.env["res.company"].create({"name": "Second Clinic"})
        doctor = self.make_user("other_doctor", ["scidecs_clinic.group_clinic_doctor", "scidecs_clinic.group_clinic_manager",
                                                 "scidecs_clinic.group_clinic_reception", "scidecs_clinic.group_clinic_lab"], other)
        env = self.env(user=doctor, context={"allowed_company_ids": other.ids})
        for name in ("clinic.patient", "clinic.doctor", "clinic.appointment", "clinic.visit", "clinic.vitals", "clinic.allergy",
                     "clinic.visit.diagnosis", "clinic.doctor.schedule", "clinic.access.log"):
            self.assertFalse(env[name].search([]), name)
        with self.assertRaises(AccessError):
            env["clinic.visit"].browse(visit.id).read(["complaint"])
        with self.assertRaises(AccessError):
            env["clinic.note"].create({"visit_id": visit.id, "text": "x"})
        mine = env["clinic.patient"].create({"name": "Elsewhere"})
        self.assertEqual(mine.company_id, other)
        with self.assertRaises(UserError):
            env["clinic.appointment"].create({"patient_id": mine.id, "doctor_id": self.doctor.id, "company_id": other.id}).flush_recordset()

    def test_areas_switch_menus(self):
        menu = self.env.ref("scidecs_clinic.menu_lab")
        group = self.env.ref("scidecs_clinic.group_clinic_use_lab")
        user = self.users["lab"]
        self.assertTrue(user.has_group("scidecs_clinic.group_clinic_use_lab"))
        self.assertIn(menu.id, self.env["ir.ui.menu"].with_user(user)._visible_menu_ids())
        self.env["res.config.settings"].create({"group_clinic_use_lab": False}).execute()
        self.env.invalidate_all()
        self.assertNotIn(group, self.env.ref("base.group_user").implied_ids)
        self.assertNotIn(menu.id, self.env["ir.ui.menu"].with_user(user)._visible_menu_ids())

    def test_counts_only_in_usage_report(self):
        stats = self.env["clinic.usage"]._stats()
        self.assertGreaterEqual(stats["patient"], 2)
        self.assertTrue(all(isinstance(v, int) for v in stats.values()))


@tagged("post_install", "-at_install")
class TestQueueScreen(ClinicCommon, HttpCase):

    def test_waiting_room_screen(self):
        self.walk_in()
        self.users["reception"].password = "clinic_reception_test"
        self.users["billing"].password = "clinic_billing_test"
        self.authenticate("clinic_reception", "clinic_reception_test")
        page = self.url_open("/clinic/queue")
        self.assertEqual(page.status_code, 200)
        self.assertIn("A-001", page.text)
        self.assertNotIn("Ravi", page.text)
        self.authenticate("clinic_billing", "clinic_billing_test")
        self.assertEqual(self.url_open("/clinic/queue").status_code, 404)
