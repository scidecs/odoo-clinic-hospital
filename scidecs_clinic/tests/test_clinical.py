# -*- coding: utf-8 -*-
from datetime import datetime, timedelta

from freezegun import freeze_time

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import ClinicCommon


@tagged("post_install", "-at_install")
class TestClinical(ClinicCommon):

    def test_sign_freezes_the_visit(self):
        visit = self.open_visit()
        with self.assertRaises(UserError):
            visit.action_sign()  # empty
        self.fill(visit)
        visit.vital_ids = [(0, 0, {"pulse": 72, "height": 170, "weight": 65})]
        self.assertAlmostEqual(visit.vital_ids.bmi, 22.5, 1)
        visit.action_sign()
        self.assertEqual((visit.state, visit.signed_by_id), ("signed", self.users["doctor"]))
        for change in (lambda: visit.write({"plan": "x"}), lambda: visit.diagnosis_ids.write({"name": "x"}),
                       lambda: visit.diagnosis_ids.unlink(), lambda: visit.vital_ids.write({"pulse": 80}),
                       lambda: self.model("nurse", "clinic.vitals").create({"visit_id": visit.id, "pulse": 80}),
                       lambda: visit.with_context(clinic_workflow=True).write({"state": "open"}),
                       lambda: visit.action_cancel(), lambda: visit.sudo().unlink()):
            with self.assertRaises(UserError):
                change()
        note = self.model("nurse", "clinic.note").create({"visit_id": visit.id, "text": "Called back", "user_id": self.users["lab"].id})
        self.assertEqual(note.user_id, self.users["nurse"], "The real author is recorded")
        with self.assertRaises((UserError, AccessError)):
            note.text = "changed"

    def test_only_the_visits_doctor_signs(self):
        colleague = self.make_user("colleague", ["scidecs_clinic.group_clinic_doctor"])
        visit = self.fill(self.open_visit())
        with self.assertRaises(UserError):
            visit.with_user(colleague).action_sign()
        with self.assertRaises(UserError):
            self.as_("nurse", visit).action_sign()

    def test_nurse_limits(self):
        visit = self.as_("nurse", self.open_visit())
        visit.write({"complaint": "Cough", "vital_ids": [(0, 0, {"temperature": 38.2})]})
        with self.assertRaises(UserError):
            visit.assessment = "Bronchitis"
        with self.assertRaises(AccessError):
            self.model("nurse", "clinic.prescription").create({"patient_id": self.patient.id, "doctor_id": self.doctor.id})

    def test_patient_of_a_record_is_fixed(self):
        visit = self.open_visit()
        with self.assertRaises(UserError):
            visit.patient_id = self.other_patient
        with self.assertRaises(ValidationError):
            self.model("doctor", "clinic.prescription").create({
                "patient_id": self.other_patient.id, "doctor_id": self.doctor.id, "visit_id": visit.id})

    def test_vitals_typing_errors(self):
        visit = self.open_visit()
        for vals in ({"temperature": 101}, {"spo2": 120}, {"bp_systolic": 80, "bp_diastolic": 120}):
            with self.assertRaises(ValidationError):
                visit.vital_ids = [(0, 0, vals)]

    def test_allergies(self):
        patient = self.as_("nurse", self.patient)
        self.assertEqual(patient.allergy_state, "unknown")
        patient.no_known_allergies = True
        self.assertEqual(patient.allergy_state, "none")
        patient.allergy_ids = [(0, 0, {"name": "Penicillin", "reaction": "Rash", "severity": "3"})]
        self.assertEqual((patient.allergy_state, patient.no_known_allergies), ("yes", False))
        visit = self.open_visit()
        self.assertEqual(visit.allergy_summary, "Penicillin (Rash)")
        with self.assertRaises(ValidationError):
            patient.no_known_allergies = True
        with self.assertRaises(AccessError):
            patient.allergy_ids.unlink()
        patient.allergy_ids.active = False
        patient.invalidate_recordset()
        self.assertEqual(patient.allergy_state, "unknown")

    def test_age_and_duplicates(self):
        patient = self.env["clinic.patient"].create({"name": "Baby Sample", "age_years": 30})
        self.assertTrue(patient.birth_estimated)
        self.assertEqual(patient.age_years, 30)
        twin = self.env["clinic.patient"].new({"name": "ravi sample", "phone": "+91 90000 00001"})
        self.assertEqual(twin.duplicate_ids.ids, self.patient.ids)
        self.assertNotEqual(self.patient.mrn, self.other_patient.mrn)

    def test_lab_order(self):
        test = self.env["clinic.lab.test"].create({
            "name": "Blood Count", "price": 300, "parameter_ids": [
                (0, 0, {"name": "Haemoglobin", "unit": "g/dL", "range_ids": [
                    (0, 0, {"sex": "female", "low": 12, "high": 15}), (0, 0, {"sex": "male", "low": 13, "high": 17})]}),
                (0, 0, {"name": "Film", "kind": "text", "optional": True})]})
        visit = self.open_visit()
        order = self.model("doctor", "clinic.lab.order").create({
            "patient_id": self.patient.id, "doctor_id": self.doctor.id, "visit_id": visit.id, "test_ids": [(6, 0, test.ids)]})
        order.action_order()
        with self.assertRaises(UserError):
            order.action_sample()  # not laboratory staff
        lab = self.as_("lab", order)
        lab.action_sample()
        self.assertEqual(self.charges(order).amount, 300)
        result = lab.result_ids[0]
        self.assertEqual(result.range_label, "13 - 17")
        with self.assertRaises(UserError):
            lab.action_approve()  # no result yet
        for wrong in ("1,5", "abc", "nan"):
            with self.assertRaises(ValidationError):
                result.value = wrong
        for value, flag in (("0", "low"), ("13", False), ("17.01", "high"), ("12.9", "low")):
            result.value = value
            self.assertEqual(result.flag, flag)
        with self.assertRaises(UserError):
            result.low = 1
        test.parameter_ids.range_ids.filtered(lambda r: r.sex == "male").low = 10
        lab.action_approve()
        self.assertEqual((result.range_label, result.flag, order.has_flag), ("13 - 17", "low", True))
        with self.assertRaises(UserError):
            result.value = "14"
        # A correction replaces the report and leaves the first one readable
        new = self.model("lab", "clinic.lab.order").browse(lab.action_correct()["res_id"])
        new.result_ids[0].value = "14"
        with self.assertRaises(UserError):
            new.action_approve()  # no reason
        new.correction_reason = "Sample mixed up"
        new.action_approve()
        self.assertEqual((order.state, new.state, result.value), ("replaced", "approved", "12.9"))
        self.assertFalse(self.charges(new))

    def test_lab_range_needs_known_sex_and_age(self):
        test = self.env["clinic.lab.test"].create({"name": "T", "parameter_ids": [(0, 0, {"name": "V", "range_ids": [
            (0, 0, {"age_from": 0, "age_to": 18, "low": 1, "high": 2}), (0, 0, {"age_from": 18, "low": 3, "high": 4})]})]})
        for patient, label in ((self.patient, "3 - 4"), (self.other_patient, False)):
            order = self.model("lab", "clinic.lab.order").create({"patient_id": patient.id, "test_ids": [(6, 0, test.ids)]})
            order.action_order()
            order.action_sample()
            self.assertEqual(order.result_ids.range_label, label)

    # ------------------------------------------------------------------ inpatients
    def ward(self):
        return self.env["clinic.ward"].create({"name": "General", "bed_ids": [
            (0, 0, {"name": "1", "rate": 1000}), (0, 0, {"name": "2", "rate": 2000})]})

    def admit(self, bed, patient=None):
        admission = self.model("nurse", "clinic.admission").create({
            "patient_id": (patient or self.patient).id, "doctor_id": self.doctor.id, "first_bed_id": bed.id, "reason": "Pneumonia"})
        admission.action_admit()
        return admission

    def test_one_bed_one_patient(self):
        one, two = self.ward().bed_ids
        admission = self.admit(one)
        self.assertEqual((one.state, one.patient_name, admission.bed_id), ("taken", "Ravi Sample", one))
        with self.assertRaises(UserError):
            self.admit(one, self.other_patient)
        with self.assertRaises(UserError):
            self.admit(two)  # the same patient twice
        with self.assertRaises(ValidationError):
            one.out_of_use = True
        two.out_of_use = True
        with self.assertRaises(UserError):
            self.admit(two, self.other_patient)

    def test_transfer_discharge_and_bed_days(self):
        one, two = self.ward().bed_ids
        base = datetime(2027, 1, 10, 6, 0)
        with freeze_time(base):
            admission = self.admit(one)
        with freeze_time(base + timedelta(days=2)):
            wizard = self.model("nurse", "clinic.transfer.wizard").create({"admission_id": admission.id, "bed_id": two.id})
            wizard.action_move()
            self.assertEqual((one.state, two.state, admission.bed_id), ("free", "taken", two))
        doctor = self.as_("doctor", admission)
        with freeze_time(base + timedelta(days=3)):
            with self.assertRaises(UserError):
                doctor.action_discharge()  # no summary
            with self.assertRaises(UserError):
                admission.course = "Improved"  # nurse
            doctor.write({"course": "Improved", "advice": "Rest", "diagnosis_ids": [(0, 0, {"name": "Pneumonia"})]})
            with self.assertRaises(UserError):
                admission.action_discharge()  # nurse
            doctor.action_discharge()
        self.assertEqual((admission.state, two.state), ("discharged", "free"))
        self.assertEqual(sorted(self.charges(admission).mapped("amount")), [2000, 2000])  # 2 x 1000 and 1 x 2000
        with self.assertRaises(UserError):
            doctor.advice = "x"
        self.model("doctor", "clinic.note").create({"admission_id": admission.id, "text": "Report arrived later"})

    def test_same_day_stay_is_one_day(self):
        bed = self.ward().bed_ids[0]
        with freeze_time(datetime(2027, 1, 10, 6, 0)):
            admission = self.admit(bed)
            doctor = self.as_("doctor", admission)
            doctor.write({"course": "Observed", "advice": "Rest", "diagnosis_ids": [(0, 0, {"name": "Fall"})]})
            doctor.action_discharge()
        self.assertEqual(self.charges(admission).quantity, 1)

    # ------------------------------------------------------------------ print-outs
    def test_print_outs(self):
        test = self.env["clinic.lab.test"].create({"name": "Sugar", "parameter_ids": [(0, 0, {"name": "Glucose"})]})
        order = self.model("lab", "clinic.lab.order").create({"patient_id": self.patient.id, "test_ids": [(6, 0, test.ids)]})
        order.action_order()
        order.action_sample()
        order.result_ids.value = "95"
        Report = self.env["ir.actions.report"]
        with self.assertRaises(UserError):
            Report.with_user(self.users["lab"])._render_qweb_html("scidecs_clinic.print_lab", order.ids)
        order.action_approve()
        visit = self.fill(self.open_visit())
        visit.write({"plan": "<b>Rest</b>", "vital_ids": [(0, 0, {"bp_systolic": 120, "bp_diastolic": 80})]})
        rx = self.model("doctor", "clinic.prescription").create({
            "patient_id": self.patient.id, "doctor_id": self.doctor.id, "visit_id": visit.id,
            "line_ids": [(0, 0, {"name": "Paracetamol 500", "dose": "1 tablet"})]})
        visit.action_sign()
        self.assertEqual(rx.state, "signed", "Signing the visit signs its prescriptions")
        with freeze_time(datetime(2027, 1, 10, 6, 0)):
            admission = self.as_("doctor", self.admit(self.ward().bed_ids[0]))
            admission.write({"course": "Fine", "advice": "Rest", "diagnosis_ids": [(0, 0, {"name": "Fall"})]})
            admission.action_discharge()
        for role, name, record, text in (
                ("lab", "print_lab", order, "95"), ("doctor", "print_visit", visit, "&lt;b&gt;Rest"),
                ("doctor", "print_prescription", rx, "Paracetamol 500"), ("nurse", "print_discharge", admission, "Fall"),
                ("reception", "print_token", visit.sudo().appointment_id, "A-001")):
            html = Report.with_user(self.users[role])._render_qweb_html("scidecs_clinic." + name, record.ids)[0].decode()
            self.assertIn(text, html)
        with self.assertRaises(AccessError):
            Report.with_user(self.users["reception"])._render_qweb_html("scidecs_clinic.print_visit", visit.ids)
        self.assertTrue(self.env["clinic.access.log"].search([("kind", "=", "print"), ("res_model", "=", "clinic.visit"), ("res_id", "=", visit.id)]))
