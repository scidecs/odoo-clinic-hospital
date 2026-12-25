# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .compat import NO_SUM, QTY_DIGITS, check_access

KINDS = [("consultation", "Consultation"), ("pharmacy", "Pharmacy"), ("lab", "Laboratory"), ("bed", "Bed"), ("other", "Other")]


class ClinicCharge(models.Model):
    """Something to bill. The clinical steps create charges; billing turns them into normal Odoo invoices."""
    _name = "clinic.charge"
    _description = "Patient Charge"
    _order = "date desc, id desc"
    _check_company_auto = True

    date = fields.Date(required=True, default=fields.Date.context_today)
    patient_id = fields.Many2one("clinic.patient", string="Patient", required=True, ondelete="restrict", index=True, check_company=True)
    company_id = fields.Many2one("res.company", string="Company", required=True, index=True, default=lambda self: self.env.company)
    kind = fields.Selection(KINDS, default="other", required=True)
    product_id = fields.Many2one("product.product", string="Service or Product", required=True, ondelete="restrict",
                                 default=lambda self: self.env.ref("scidecs_clinic.product_other", raise_if_not_found=False),
                                 help="Decides the tax and the income account.")
    name = fields.Char(string="Description", compute="_compute_name", store=True, precompute=True, readonly=False,
                       required=True)
    quantity = fields.Float(required=True, default=1, digits=QTY_DIGITS, **NO_SUM)
    currency_id = fields.Many2one(related="company_id.currency_id")
    price_unit = fields.Monetary(string="Price", compute="_compute_price_unit", store=True, readonly=False, **NO_SUM)
    amount = fields.Monetary(string="Amount Before Tax", compute="_compute_amount", store=True)
    origin = fields.Char(string="From", readonly=True)
    source_model = fields.Char(readonly=True, index=True)
    source_id = fields.Integer(readonly=True, index=True)
    move_id = fields.Many2one("account.move", string="Invoice", readonly=True, copy=False, ondelete="restrict", index=True)
    cancelled = fields.Boolean(readonly=True, copy=False)
    cancel_reason = fields.Char(copy=False)
    state = fields.Selection(string="Status", selection=[("to_invoice", "To Invoice"), ("invoiced", "Invoiced"), ("cancelled", "Cancelled")],
                             compute="_compute_state", store=True, index=True)
    payment_state = fields.Selection(related="move_id.payment_state", string="Payment")

    @api.depends("product_id")
    def _compute_name(self):
        for rec in self:
            rec.name = rec.product_id.name or rec.name

    @api.depends("product_id")
    def _compute_price_unit(self):
        for rec in self:
            rec.price_unit = rec.product_id.lst_price

    @api.depends("quantity", "price_unit")
    def _compute_amount(self):
        for rec in self:
            rec.amount = rec.currency_id.round(rec.quantity * rec.price_unit) if rec.currency_id else 0

    @api.depends("cancelled", "move_id.state")
    def _compute_state(self):
        for rec in self:
            rec.state = ("cancelled" if rec.cancelled else
                         "invoiced" if rec.move_id and rec.move_id.state != "cancel" else "to_invoice")

    @api.constrains("price_unit")
    def _check_price(self):
        for rec in self:
            if rec.price_unit < 0:
                raise ValidationError(self.env._("A price can't be negative. Cancel the charge or change the invoice instead."))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                for name in ("origin", "source_model", "source_id", "move_id", "cancelled"):
                    vals.pop(name, None)
                if vals.get("quantity", 1) <= 0:
                    raise UserError(self.env._("Enter a quantity above zero."))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            if {"origin", "source_model", "source_id", "move_id", "cancelled"} & set(vals):
                raise UserError(self.env._("Use the buttons to invoice or cancel a charge."))
            if any(rec.state != "to_invoice" for rec in self):
                raise UserError(self.env._("Only charges that are not invoiced yet can be changed."))
            if vals.get("quantity", 1) <= 0:
                raise UserError(self.env._("Enter a quantity above zero."))
            if "patient_id" in vals or "company_id" in vals:
                raise UserError(self.env._("A charge can't be moved to another patient or company. Cancel it and add a new one."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _never_delete(self):
        raise UserError(self.env._("Charges can't be deleted. Cancel them instead."))

    def action_cancel(self):
        check_access(self, "write")
        for rec in self:
            if rec.state != "to_invoice":
                raise UserError(self.env._("%s is already invoiced or cancelled.", rec.name))
        self.sudo().write({"cancelled": True})
        return True

    @api.model
    def _cancel_for(self, record):
        """The service was undone: drop charges not invoiced yet, and give the others back with the next invoice."""
        charges = self.sudo().search([("source_model", "=", record._name), ("source_id", "=", record.id),
                                      ("cancelled", "=", False), ("quantity", ">", 0)])
        for charge in charges:
            if charge.state == "to_invoice":
                charge.cancelled = True
            elif charge.move_id.state == "draft":
                raise UserError(self.env._(
                    "%(name)s is on draft invoice for this patient. Ask billing to post or cancel that invoice first.", name=charge.origin))
            elif charge.move_id.payment_state != "reversed":  # billing already gave it back
                charge.copy({"quantity": -charge.quantity, "name": self.env._("Taken back: %s", charge.name),
                             "date": fields.Date.context_today(self)})

    def action_create_invoices(self):
        """One draft invoice per patient (a credit note when more is given back than billed)."""
        charges = self.filtered(lambda c: c.state == "to_invoice")
        if not charges:
            raise UserError(self.env._("There is nothing to invoice."))
        moves = self.env["account.move"]
        for patient in charges.patient_id:
            for company in charges.filtered(lambda c: c.patient_id == patient).company_id:
                moves |= charges.filtered(lambda c: c.patient_id == patient and c.company_id == company)._invoice(patient, company)
        action = {"type": "ir.actions.act_window", "name": self.env._("Patient Invoices"), "res_model": "account.move",
                  "view_mode": "list,form", "domain": [("id", "in", moves.ids)]}
        if len(moves) == 1:
            action.update(view_mode="form", res_id=moves.id)
        return action

    def _invoice(self, patient, company):
        journal = self.env["account.journal"].search([("type", "=", "sale"), ("company_id", "=", company.id)], limit=1)
        if not journal:
            raise UserError(self.env._(
                "%s has no sales journal. Choose a country package in the settings of the Invoicing app first.", company.name))
        sign = -1 if sum(self.mapped("amount")) < 0 else 1
        lines = []
        if company.clinic_invoice_detail == "summary":
            labels = dict(self._fields["kind"]._description_selection(self.env))
            groups = {}
            for charge in self.sorted("id"):
                # Lines may only be joined when tax and income account are the same.
                product = charge.product_id.with_company(company)
                taxes = product.taxes_id.filtered(lambda t: t.company_id == company)
                account = product.product_tmpl_id.get_product_accounts()["income"]
                key = (charge.kind, tuple(sorted(taxes.ids)), account.id)
                groups[key] = groups.get(key, 0) + charge.amount
            for (kind, taxes, account), amount in groups.items():
                vals = {"name": labels[kind], "quantity": 1, "price_unit": sign * amount, "tax_ids": [(6, 0, list(taxes))]}
                if account:
                    vals["account_id"] = account
                lines.append((0, 0, vals))
        else:
            for charge in self.sorted("id"):
                lines.append((0, 0, {"product_id": charge.product_id.id, "name": charge.name,
                                     "quantity": sign * charge.quantity, "price_unit": charge.price_unit}))
        move = self.env["account.move"].with_company(company).create({
            "move_type": "out_invoice" if sign > 0 else "out_refund", "partner_id": patient._clinic_bill_to().id,
            "company_id": company.id, "journal_id": journal.id, "invoice_date": fields.Date.context_today(self),
            "invoice_origin": patient.mrn, "invoice_line_ids": lines,
        })
        self.sudo().write({"move_id": move.id})
        return move

    def action_open_invoice(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "account.move", "res_id": self.move_id.id, "view_mode": "form"}


class AccountMove(models.Model):
    _inherit = "account.move"

    @api.ondelete(at_uninstall=False)
    def _clinic_release_charges(self):
        """A deleted draft invoice gives its charges back to the To Invoice list."""
        self.env["clinic.charge"].sudo().search([("move_id", "in", self.ids)]).write({"move_id": False})
