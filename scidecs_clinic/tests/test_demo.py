# -*- coding: utf-8 -*-
from odoo.tests import TransactionCase, tagged
from odoo.tools import convert_file


@tagged("post_install", "-at_install")
class TestDemo(TransactionCase):

    def test_demo_file_loads(self):
        convert_file(self.env, "scidecs_clinic", "demo/clinic_demo.xml", {}, "init", True)
        medicine = self.env.ref("scidecs_clinic.demo_medicine_0")
        self.assertEqual(medicine.qty_available, 460)
        doctor = self.env.ref("scidecs_clinic.demo_doctor_0")
        self.assertTrue(doctor._free_slots(doctor.company_id._clinic_today()))
        self.assertEqual(self.env.ref("scidecs_clinic.demo_patient_0").allergy_state, "yes")
