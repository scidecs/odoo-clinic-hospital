# -*- coding: utf-8 -*-
import re

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .compat import check_access

SAMPLES = [("blood", "Blood"), ("urine", "Urine"), ("stool", "Stool"), ("swab", "Swab"), ("sputum", "Sputum"),
           ("tissue", "Tissue"), ("other", "Other")]


def to_number(text):
    """'12.5' -> 12.5; None when it isn't a plain number. A comma is refused: 1,5 means 1.5 to some and 15 to others."""
    text = str(text or "").strip()
    return float(text) if re.fullmatch(r"[+-]?\d+(\.\d+)?", text) else None


class ClinicLabTest(models.Model):
    _name = "clinic.lab.test"
    _description = "Lab Test"
    _order = "sequence, name"
    _rec_names_search = ["name", "code"]

    name = fields.Char(required=True, translate=True)
    code = fields.Char()
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", string="Company", index=True, help="Empty: shared by all companies.")
    sample = fields.Selection(SAMPLES, default="blood", required=True)
    product_id = fields.Many2one("product.product", string="Billed As", required=True, ondelete="restrict",
                                 default=lambda self: self.env.ref("scidecs_clinic.product_lab_test", raise_if_not_found=False),
                                 help="Decides the tax and the income account.")
    price = fields.Float(digits="Product Price")
    preparation = fields.Text(string="Preparation", help="For example fasting for 10 hours.")
    parameter_ids = fields.One2many("clinic.lab.parameter", "test_id", string="Values to Report", copy=True)

    @api.constrains("price")
    def _check_price(self):
        if any(rec.price < 0 for rec in self):
            raise ValidationError(self.env._("A price can't be negative."))


class ClinicLabParameter(models.Model):
    _name = "clinic.lab.parameter"
    _description = "Lab Test Value"
    _order = "sequence, id"

    test_id = fields.Many2one("clinic.lab.test", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string="Value", required=True, translate=True)
    kind = fields.Selection([("number", "Number"), ("text", "Text")], default="number", required=True)
    unit = fields.Char()
    optional = fields.Boolean(help="The report can be approved without it.")
    range_ids = fields.One2many("clinic.lab.range", "parameter_id", string="Reference Ranges", copy=True)
    range_summary = fields.Char(string="Ranges", compute="_compute_range_summary")

    @api.depends("range_ids.label", "range_ids.sex", "range_ids.age_from", "range_ids.age_to")
    def _compute_range_summary(self):
        for rec in self:
            rec.range_summary = "; ".join(r._describe() for r in rec.range_ids)


class ClinicLabRange(models.Model):
    _name = "clinic.lab.range"
    _description = "Lab Reference Range"
    _order = "sequence, id"

    parameter_id = fields.Many2one("clinic.lab.parameter", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(default=10)
    sex = fields.Selection([("any", "Anyone"), ("male", "Male"), ("female", "Female")], default="any", required=True)
    age_from = fields.Float(string="Age From", help="Years, included.")
    age_to = fields.Float(string="Age Up To", help="Years, not included. 0: no limit.")
    bound = fields.Selection([("between", "From - to"), ("max", "Up to"), ("min", "At least"), ("text", "Text only")],
                             default="between", required=True)
    low = fields.Float(digits=(16, 4))
    high = fields.Float(digits=(16, 4))
    text = fields.Char(string="Text", help="For example Negative. It is printed, not compared.")
    label = fields.Char(string="Printed As", compute="_compute_label", store=True)

    @api.depends("bound", "low", "high", "text")
    def _compute_label(self):
        for rec in self:
            rec.label = {"between": "%g - %g" % (rec.low, rec.high), "max": "≤ %g" % rec.high,
                         "min": "≥ %g" % rec.low, "text": rec.text or ""}.get(rec.bound)

    def _describe(self):
        self.ensure_one()
        who = dict(self._fields["sex"]._description_selection(self.env))[self.sex] if self.sex != "any" else ""
        age = ("%g+" % self.age_from if not self.age_to else "%g-%g" % (self.age_from, self.age_to)) if self.age_from or self.age_to else ""
        whom = " ".join(filter(None, [who, age and self.env._("age %s", age)]))
        return ": ".join(filter(None, [whom, self.label]))

    @api.constrains("bound", "low", "high", "age_from", "age_to")
    def _check_range(self):
        for rec in self:
            if rec.bound == "between" and rec.low >= rec.high:
                raise ValidationError(self.env._("A reference range must go from a lower to a higher value."))
            if rec.age_from < 0 or rec.age_to and rec.age_to <= rec.age_from:
                raise ValidationError(self.env._("Check the ages of the reference range."))

    def _matches(self, sex, age):
        """False when the range depends on a sex or an age that isn't known."""
        self.ensure_one()
        if self.sex != "any" and self.sex != sex:
            return False
        if self.age_from or self.age_to:
            if age is False or age < self.age_from or (self.age_to and age >= self.age_to):
                return False
        return True


class ClinicLabOrder(models.Model):
    _name = "clinic.lab.order"
    _description = "Lab Order"
    _inherit = ["clinic.signed.mixin", "mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _check_company_auto = True
    _clinic_sequence = ("name", "clinic.lab.order")
    _clinic_locked_states = ("approved", "replaced", "cancelled")
    _clinic_workflow_fields = ("state", "name", "ordered_on", "sampled_on", "sampled_by_id", "approved_on", "approved_by_id",
                               "replaces_id", "replaced_by_id")

    name = fields.Char(string="Lab No.", readonly=True, copy=False)
    patient_id = fields.Many2one("clinic.patient", string="Patient", required=True, ondelete="restrict", index=True, check_company=True)
    doctor_id = fields.Many2one("clinic.doctor", string="Ordered By", ondelete="restrict", check_company=True)
    referred_by = fields.Char(string="Outside Doctor", help="For patients sent by a doctor who doesn't work here.")
    company_id = fields.Many2one("res.company", string="Company", required=True, index=True, default=lambda self: self.env.company)
    visit_id = fields.Many2one("clinic.visit", string="Visit", ondelete="restrict", index=True, check_company=True,
                               groups="scidecs_clinic.group_clinic_nurse")
    admission_id = fields.Many2one("clinic.admission", string="Admission", ondelete="restrict", index=True, check_company=True,
                                   groups="scidecs_clinic.group_clinic_nurse")
    urgent = fields.Boolean()
    test_ids = fields.Many2many("clinic.lab.test", string="Tests", domain="[('company_id', 'in', (company_id, False))]")
    question = fields.Char(string="Note to the Lab")
    state = fields.Selection(string="Status", selection=[
        ("draft", "Draft"), ("ordered", "Ordered"), ("sampled", "Sample Taken"), ("approved", "Approved"),
        ("replaced", "Replaced"), ("cancelled", "Cancelled"),
    ], default="draft", required=True, readonly=True, copy=False, index=True, tracking=True)
    ordered_on = fields.Datetime(readonly=True, copy=False)
    sampled_on = fields.Datetime(string="Sample Taken On", readonly=True, copy=False)
    sampled_by_id = fields.Many2one("res.users", string="Sample Taken By", readonly=True, copy=False)
    approved_on = fields.Datetime(readonly=True, copy=False)
    approved_by_id = fields.Many2one("res.users", string="Approved By", readonly=True, copy=False)
    result_ids = fields.One2many("clinic.lab.result", "order_id", string="Results")
    has_flag = fields.Boolean(string="Outside Range", compute="_compute_has_flag", store=True)
    comment = fields.Text(string="Lab Comment")
    replaces_id = fields.Many2one("clinic.lab.order", string="Corrects", readonly=True, copy=False, ondelete="restrict")
    replaced_by_id = fields.Many2one("clinic.lab.order", string="Corrected By", readonly=True, copy=False, ondelete="restrict")
    correction_reason = fields.Char(string="Reason for Correction")
    age = fields.Char(related="patient_id.age")
    sex = fields.Selection(related="patient_id.sex")

    @api.depends("name", "patient_id.name")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = "%s - %s" % (rec.name, rec.patient_id.name) if rec.name else rec.patient_id.name or ""

    @api.depends("result_ids.flag")
    def _compute_has_flag(self):
        for rec in self:
            rec.has_flag = any(r.flag in ("low", "high") for r in rec.result_ids)

    @api.constrains("patient_id", "visit_id", "admission_id")
    def _check_same_patient(self):
        for rec in self.sudo():
            if rec.visit_id.patient_id - rec.patient_id or rec.admission_id.patient_id - rec.patient_id:
                raise ValidationError(self.env._("The visit or admission belongs to another patient."))

    def write(self, vals):
        if not self.env.su and "test_ids" in vals and any(rec.state not in ("draft", "ordered") for rec in self):
            raise UserError(self.env._("The sample was taken: tests can't be changed. Create another lab order."))
        return super().write(vals)

    def _check_lab(self):
        check_access(self, "write")
        if not self.env.user.has_group("scidecs_clinic.group_clinic_lab"):
            raise UserError(self.env._("Only laboratory staff can do this."))

    def _check_state(self, state):
        for rec in self:
            if rec.state != state:
                raise UserError(self.env._("%s is not at this step any more. Reload the page.", rec.display_name))

    def action_order(self):
        check_access(self, "write")
        self._check_state("draft")
        if any(not rec.test_ids for rec in self):
            raise UserError(self.env._("Choose at least one test."))
        self.sudo().write({"state": "ordered", "ordered_on": fields.Datetime.now()})
        return True

    def action_sample(self):
        """Sample taken: prepare the result lines and charge the tests."""
        self._check_lab()
        self._check_state("ordered")
        for rec in self:
            rec._clinic_lock()
            if not rec.test_ids:
                raise UserError(self.env._("Choose at least one test."))
            without = rec.test_ids.filtered(lambda t: not t.parameter_ids)
            if without:
                raise UserError(self.env._("Add the values to report to: %s.", ", ".join(without.mapped("name"))))
            rec._prepare_results()
            for test in rec.test_ids.filtered("price"):
                self.env["clinic.charge"].sudo().create({
                    "patient_id": rec.patient_id.id, "company_id": rec.company_id.id, "kind": "lab",
                    "product_id": test.product_id.id, "name": test.name, "quantity": 1, "price_unit": test.price,
                    "origin": rec.name, "source_model": rec._name, "source_id": rec.id,
                })
            rec.sudo().write({"state": "sampled", "sampled_on": fields.Datetime.now(), "sampled_by_id": self.env.uid})
        return True

    def _prepare_results(self):
        """Result lines keep a copy of the unit and range, so later changes to the test don't alter old reports."""
        self.ensure_one()
        patient = self.patient_id
        age = patient._age_on(fields.Date.context_today(self))
        vals = []
        for n, test in enumerate(self.test_ids.sorted(lambda t: (t.sequence, t.name))):
            for m, par in enumerate(test.parameter_ids):
                found = par.range_ids.filtered(lambda r: r._matches(patient.sex, age))[:1]
                vals.append({
                    "order_id": self.id, "sequence": n * 100 + m, "test_id": test.id, "test_name": test.name, "name": par.name,
                    "kind": par.kind, "unit": par.unit, "optional": par.optional, "range_label": found.label,
                    "bound": found.bound, "low": found.low, "high": found.high,
                })
        self.env["clinic.lab.result"].sudo().create(vals)

    def action_approve(self):
        self._check_lab()
        self._check_state("sampled")
        for rec in self:
            empty = rec.result_ids.filtered(lambda r: not r.optional and not (r.value or "").strip())
            if empty:
                raise UserError(self.env._("Enter a result for: %s.", ", ".join(empty.mapped("name"))))
            if rec.replaces_id and not rec.correction_reason:
                raise UserError(self.env._("Enter the reason for the correction. It is printed on the new report."))
            rec.sudo().write({"state": "approved", "approved_on": fields.Datetime.now(), "approved_by_id": self.env.uid})
            if rec.replaces_id:
                rec.sudo().replaces_id.write({"state": "replaced", "replaced_by_id": rec.id})
            rec._clinic_log("sign")
        return True

    def action_correct(self):
        """An approved report is never edited: a new one with the same results replaces it once approved."""
        self.ensure_one()
        self._check_lab()
        self._check_state("approved")
        self._clinic_lock()
        new = self.search([("replaces_id", "=", self.id), ("state", "=", "sampled")], limit=1)
        if not new:
            new = self.sudo().copy({"replaces_id": self.id, "state": "sampled", "ordered_on": self.ordered_on, "comment": self.comment,
                                    "sampled_on": self.sampled_on, "sampled_by_id": self.sampled_by_id.id}).with_env(self.env)
            for line in self.result_ids:
                line.sudo().copy({"order_id": new.id})
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": new.id, "view_mode": "form"}

    def action_cancel(self):
        check_access(self, "write")
        for rec in self:
            if rec.state not in ("draft", "ordered", "sampled"):
                raise UserError(self.env._("%s is approved. Use Correct Report instead.", rec.display_name))
            if rec.state == "sampled":
                rec._check_lab()
            if not rec.replaces_id:
                self.env["clinic.charge"]._cancel_for(rec)
            rec.sudo().write({"state": "cancelled"})
            rec._clinic_log("cancel")
        return True

    def action_print(self):
        self.ensure_one()
        return self.env.ref("scidecs_clinic.report_lab").report_action(self)


class ClinicLabResult(models.Model):
    _name = "clinic.lab.result"
    _description = "Lab Result"
    _inherit = "clinic.child.mixin"
    _order = "sequence, id"
    _clinic_parents = ("order_id",)

    order_id = fields.Many2one("clinic.lab.order", required=True, ondelete="restrict", index=True)
    sequence = fields.Integer(readonly=True)
    test_id = fields.Many2one("clinic.lab.test", string="Lab Test", readonly=True, ondelete="restrict")
    test_name = fields.Char(string="Test", readonly=True)
    name = fields.Char(string="Value", readonly=True)
    kind = fields.Selection([("number", "Number"), ("text", "Text")], readonly=True)
    unit = fields.Char(readonly=True)
    optional = fields.Boolean(readonly=True)
    value = fields.Char(string="Result")
    range_label = fields.Char(string="Reference Range", readonly=True)
    bound = fields.Char(readonly=True)
    low = fields.Float(digits=(16, 4), readonly=True)
    high = fields.Float(digits=(16, 4), readonly=True)
    flag = fields.Selection([("low", "Low"), ("high", "High")], compute="_compute_flag", store=True,
                            help="Only compares the number with the reference range entered by your laboratory.")
    remark = fields.Char()

    def write(self, vals):
        if not self.env.su and set(vals) - {"value", "remark"}:
            raise UserError(self.env._("Only the result and the remark can be filled in."))
        return super().write(vals)

    @api.depends("value", "kind", "bound", "low", "high")
    def _compute_flag(self):
        for rec in self:
            number = to_number(rec.value) if rec.kind == "number" else None
            rec.flag = False
            if number is not None:
                if rec.bound in ("between", "min") and number < rec.low:
                    rec.flag = "low"
                elif rec.bound in ("between", "max") and number > rec.high:
                    rec.flag = "high"

    @api.constrains("value", "kind")
    def _check_value(self):
        for rec in self:
            if rec.kind == "number" and (rec.value or "").strip() and to_number(rec.value) is None:
                raise ValidationError(self.env._(
                    "%(name)s must be a number such as 12.5, not \"%(value)s\". Use the remark for anything else.", name=rec.name, value=rec.value))
