# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import ClinicCommon


@tagged("post_install", "-at_install")
class TestPharmacyBilling(ClinicCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.medicine = cls.make_medicine("Paracetamol 500 mg", price=2)

    def dispense(self, rx):
        return self.model("pharmacist", "clinic.dispense").browse(self.as_("pharmacist", rx).action_dispense()["res_id"])

    def test_first_expiry_first(self):
        old = self.receive(self.medicine, 50, "OLD", -1)
        late = self.receive(self.medicine, 100, "LATE", 300)
        soon = self.receive(self.medicine, 6, "SOON", 30)
        rx = self.prescribe(self.open_visit(), self.medicine, 10)
        dispense = self.dispense(rx)
        self.assertEqual([(l.lot_id, l.quantity) for l in dispense.line_ids], [(soon, 6), (late, 4)])
        dispense.action_done()
        self.assertEqual((dispense.state, dispense.picking_id.state), ("done", "done"))
        self.assertEqual([self.stock(self.medicine, lot) for lot in (old, soon, late)], [50, 0, 96])
        self.assertEqual((rx.dispense_state, sum(self.charges(dispense).mapped("amount"))), ("full", 20))
        self.assertNotIn("Ravi", dispense.picking_id.origin + (dispense.picking_id.partner_id.name or ""), "Stock users see no patient")
        with self.assertRaises(UserError):
            dispense.action_done()
        with self.assertRaises(UserError):
            self.as_("pharmacist", rx).action_dispense()

    def test_expired_batch_is_refused(self):
        old = self.receive(self.medicine, 50, "OLD", -1)
        rx = self.prescribe(self.open_visit(), self.medicine, 10)
        dispense = self.dispense(rx)
        self.assertFalse(dispense.line_ids)
        self.assertIn("Paracetamol", dispense.missing)
        dispense.line_ids = [(0, 0, {"product_id": self.medicine.id, "lot_id": old.id, "quantity": 1})]
        with self.assertRaises(UserError):
            dispense.action_done()
        self.assertEqual(self.stock(self.medicine), 50)

    def test_part_and_not_more_than_prescribed(self):
        lot = self.receive(self.medicine, 4, "ONE", 100)
        rx = self.prescribe(self.open_visit(), self.medicine, 10)
        first = self.dispense(rx)
        first.line_ids.quantity = 5
        with self.assertRaises(UserError):
            first.action_done()  # only 4 in stock
        first.line_ids.quantity = 4
        first.action_done()
        self.assertEqual(rx.dispense_state, "part")
        self.env["stock.quant"]._update_available_quantity(self.medicine, self.company._clinic_location()[0], 20, lot_id=lot)
        second = self.dispense(rx)
        self.assertEqual(second.line_ids.quantity, 6)
        second.line_ids.quantity = 7
        with self.assertRaises(UserError):
            second.action_done()
        with self.assertRaises(UserError):
            self.as_("doctor", rx).action_cancel()

    def test_take_back(self):
        lot = self.receive(self.medicine, 10, "ONE", 100)
        rx = self.prescribe(self.open_visit(), self.medicine, 10)
        dispense = self.dispense(rx)
        dispense.action_done()
        dispense.action_return()
        self.assertEqual((dispense.state, dispense.return_picking_id.state, self.stock(self.medicine, lot)), ("returned", "done", 10))
        self.assertEqual((rx.dispense_state, self.charges(dispense).state), ("no", "cancelled"))
        self.dispense(rx).action_done()
        self.assertEqual(rx.dispense_state, "full")

    def test_sale_without_prescription_and_untracked(self):
        cotton = self.make_medicine("Cotton", tracking="none", price=30)
        self.receive(cotton, 5)
        dispense = self.model("pharmacist", "clinic.dispense").create({
            "patient_id": self.patient.id, "line_ids": [(0, 0, {"product_id": cotton.id, "quantity": 2})]})
        dispense.action_done()
        self.assertEqual((self.stock(cotton), dispense.amount), (3, 60))
        with self.assertRaises(UserError):
            dispense.line_ids.quantity = 9

    def test_reserved_stock_is_left_alone(self):
        lot = self.receive(self.medicine, 10, "ONE", 100)
        quant = self.env["stock.quant"].search([("lot_id", "=", lot.id)])
        self.env["stock.quant"]._update_reserved_quantity(self.medicine, quant.location_id, 8, lot_id=lot)
        dispense = self.dispense(self.prescribe(self.open_visit(), self.medicine, 10))
        self.assertEqual(dispense.line_ids.quantity, 2)

    def test_prescription_checks(self):
        visit = self.open_visit()
        with self.assertRaises(ValidationError):
            self.prescribe(visit, self.medicine, 0)
        empty = self.model("doctor", "clinic.prescription").create({"patient_id": self.patient.id, "doctor_id": self.doctor.id})
        with self.assertRaises(UserError):
            empty.action_sign()
        rx = self.prescribe(visit, self.medicine, 5)
        with self.assertRaises(UserError):
            rx.line_ids.quantity = 50
        draft = self.model("doctor", "clinic.prescription").create({
            "patient_id": self.patient.id, "doctor_id": self.doctor.id, "line_ids": [(0, 0, {"product_id": self.medicine.id, "quantity": 5})]})
        with self.assertRaises(AccessError):
            self.as_("pharmacist", draft).line_ids.quantity = 50

    # ------------------------------------------------------------------ billing
    def invoice_all(self, patient=None):
        action = self.as_("billing", patient or self.patient).action_invoice()
        return self.env["account.move"].browse(action["res_id"])

    def test_invoice(self):
        self.receive(self.medicine, 10, "ONE", 100)
        self.dispense(self.prescribe(self.open_visit(), self.medicine, 10)).action_done()
        self.model("billing", "clinic.charge").create({"patient_id": self.patient.id, "name": "Dressing", "price_unit": 80, "quantity": 2})
        self.assertFalse(self.patient.partner_id, "No contact before the first invoice")
        self.assertEqual(self.as_("billing", self.patient).charge_total, 680)
        move = self.invoice_all()
        self.assertEqual((move.move_type, move.state, move.amount_untaxed, len(move.invoice_line_ids)), ("out_invoice", "draft", 680, 3))
        self.assertEqual(move.partner_id.name, "Ravi Sample")
        with self.assertRaises(UserError):
            self.invoice_all()  # nothing left
        move.with_user(self.users["billing"]).action_post()
        self.assertEqual(set(self.env["clinic.charge"].search([("patient_id", "=", self.patient.id)]).mapped("state")), {"invoiced"})

    def test_deleted_or_cancelled_invoice_releases_charges(self):
        self.walk_in()
        charge = self.env["clinic.charge"].search([("patient_id", "=", self.patient.id)])
        self.invoice_all().unlink()
        self.assertEqual(charge.state, "to_invoice")
        self.invoice_all().button_cancel()
        self.assertEqual(charge.state, "to_invoice")
        self.assertEqual(self.invoice_all().amount_untaxed, 500)

    def test_take_back_after_invoice_gives_a_credit(self):
        self.receive(self.medicine, 10, "ONE", 100)
        visit = self.open_visit()
        dispense = self.dispense(self.prescribe(visit, self.medicine, 10))
        dispense.action_done()
        move = self.invoice_all()
        with self.assertRaises(UserError):
            dispense.action_return()  # still a draft invoice
        move.action_post()
        dispense.action_return()
        refund = self.invoice_all()
        self.assertEqual((refund.move_type, refund.amount_untaxed), ("out_refund", 20))

    def test_private_invoices(self):
        self.company.clinic_invoice_detail = "summary"
        self.receive(self.medicine, 10, "ONE", 100)
        self.dispense(self.prescribe(self.open_visit(), self.medicine, 10)).action_done()
        move = self.invoice_all()
        self.assertEqual(move.amount_untaxed, 520)
        self.assertNotIn("Paracetamol", " ".join(move.invoice_line_ids.mapped("name")))

    def test_private_invoices_keep_tax(self):
        self.company.clinic_invoice_detail = "summary"
        tax = self.company.account_sale_tax_id or self.env["account.tax"].search([("type_tax_use", "=", "sale"), ("company_id", "=", self.company.id)], limit=1)
        taxed = self.make_medicine("Syrup", tracking="none", price=100)
        taxed.taxes_id = tax
        free = self.make_medicine("Tablet", tracking="none", price=100)
        for product in (taxed, free):
            self.receive(product, 1)
        dispense = self.model("pharmacist", "clinic.dispense").create({"patient_id": self.patient.id, "line_ids": [
            (0, 0, {"product_id": p.id, "quantity": 1}) for p in (taxed, free)]})
        dispense.action_done()
        move = self.invoice_all()
        self.assertEqual(sorted(len(l.tax_ids) for l in move.invoice_line_ids), [0, 1])

    def test_charge_rules(self):
        charge = self.model("billing", "clinic.charge").create({"patient_id": self.patient.id, "name": "Dressing", "price_unit": 80})
        self.assertFalse(charge.move_id)
        for vals in ({"cancelled": True}, {"quantity": -1}, {"patient_id": self.other_patient.id}):
            with self.assertRaises(UserError):
                charge.write(vals)
        with self.assertRaises(ValidationError):
            charge.price_unit = -5
        charge.action_cancel()
        self.assertEqual(charge.state, "cancelled")
        with self.assertRaises(UserError):
            charge.sudo().unlink()
