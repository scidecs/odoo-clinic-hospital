# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import SUPERUSER_ID, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..models.clinic_doctor import to_utc
from ..models.compat import NO_BATCH, has_group_field, storable_values

G = "scidecs_clinic.group_clinic_"


class ClinicCommon(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Odoo's accounting tests run as an accountant without clinic rights; the set-up needs all of them.
        cls.env = cls.env(user=SUPERUSER_ID, context=dict(cls.env.context, allowed_company_ids=cls.env.company.ids))
        cls.company = cls.env.company
        cls.company.clinic_tz = "Asia/Kolkata"
        cls.zone = cls.company._clinic_zone()
        cls.today = cls.company._clinic_today()
        cls.users = {}
        for role in ("reception", "nurse", "doctor", "pharmacist", "lab", "billing", "manager"):
            cls.users[role] = cls.make_user(role, [G + role])
        cls.users["outsider"] = cls.make_user("outsider", ["base.group_user"])
        cls.department = cls.env["clinic.department"].create({"name": "General"})
        cls.doctor = cls.env["clinic.doctor"].create({
            "name": "Dr. Asha Example", "code": "a", "user_id": cls.users["doctor"].id, "department_id": cls.department.id,
            "fee": 500, "followup_fee": 100, "followup_days": 7, "slot_minutes": 30,
            "schedule_ids": [(0, 0, {"weekday": str(d), "hour_from": 9, "hour_to": 12}) for d in range(7)],
        })
        cls.patient = cls.env["clinic.patient"].create({
            "name": "Ravi Sample", "phone": "+91 90000 00001", "sex": "male", "birth_date": "1980-05-01"})
        cls.other_patient = cls.env["clinic.patient"].create({"name": "Meena Sample", "sex": "female"})
        cls.tomorrow = cls.today + timedelta(days=1)

    @classmethod
    def make_user(cls, name, groups, company=None):
        company = company or cls.env.company
        return cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": name, "login": "clinic_%s" % name, "company_id": company.id, "company_ids": [(6, 0, company.ids)],
            has_group_field(cls.env): [(6, 0, [cls.env.ref(g).id for g in groups + ["base.group_user"]])],
        })

    def at(self, hour, day=None):
        return to_utc(day or self.tomorrow, hour, self.zone)

    def as_(self, role, record):
        return record.with_user(self.users[role]).with_company(self.company)

    def model(self, role, name):
        return self.env[name].with_user(self.users[role]).with_company(self.company)

    def book(self, hour=9, patient=None, role="reception", **vals):
        return self.model(role, "clinic.appointment").create(dict({
            "patient_id": (patient or self.patient).id, "doctor_id": self.doctor.id, "start": self.at(hour), "minutes": 30}, **vals))

    def walk_in(self, patient=None, **vals):
        """A walk-in that has arrived."""
        appointment = self.model("reception", "clinic.appointment").create(dict({
            "patient_id": (patient or self.patient).id, "doctor_id": self.doctor.id, "kind": "walk_in",
            "start": fields.Datetime.now()}, **vals))
        appointment.action_arrive()
        return appointment

    def open_visit(self, patient=None):
        appointment = self.walk_in(patient)
        self.as_("doctor", appointment).action_start()
        return self.as_("doctor", self.env["clinic.visit"].browse(appointment.sudo().visit_id.id))

    def fill(self, visit):
        visit.write({"complaint": "Fever", "diagnosis_ids": [(0, 0, {"name": "Viral fever"})]})
        return visit

    @classmethod
    def make_medicine(cls, name, tracking="lot", price=10):
        return cls.env["product.product"].create({
            "name": name, **storable_values(cls.env), "tracking": tracking if tracking != "none" else NO_BATCH, "clinic_medicine": True, "list_price": price,
            "use_expiration_date": tracking == "lot", "taxes_id": [(6, 0, [])]})

    @classmethod
    def receive(cls, product, qty, lot_name=None, days=None, location=None):
        lot = cls.env["stock.lot"]
        if lot_name:
            lot = lot.create({"name": lot_name, "product_id": product.id, "company_id": cls.company.id})
            lot.expiration_date = fields.Datetime.now() + timedelta(days=days) if days is not None else False
        cls.env["stock.quant"]._update_available_quantity(product, location or cls.company._clinic_location()[0], qty, lot_id=lot)
        return lot

    def prescribe(self, visit, product, qty, **vals):
        rx = self.model("doctor", "clinic.prescription").create({
            "patient_id": visit.patient_id.id, "doctor_id": self.doctor.id, "visit_id": visit.id,
            "line_ids": [(0, 0, dict({"product_id": product.id, "quantity": qty, "dose": "1 tablet", "days": 5}, **vals))]})
        rx.action_sign()
        return rx

    def stock(self, product, lot=None):
        return sum(self.env["stock.quant"].search([
            ("product_id", "=", product.id), ("location_id", "child_of", self.company._clinic_location()[0].id)]
            + ([("lot_id", "=", lot.id)] if lot else [])).mapped("quantity"))

    def charges(self, record):
        return self.env["clinic.charge"].search([("source_model", "=", record._name), ("source_id", "=", record.id)])
