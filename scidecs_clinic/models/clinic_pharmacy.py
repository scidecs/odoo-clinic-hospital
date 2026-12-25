# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_is_zero

from .compat import BY_BATCH, QTY_DIGITS, check_access, has_field, is_stocked, move_uom_field, storable_values

ROUTES = [("oral", "By mouth"), ("topical", "On the skin"), ("eye", "Eye"), ("ear", "Ear"), ("nose", "Nose"),
          ("inhaled", "Inhaled"), ("rectal", "Rectal"), ("vaginal", "Vaginal"), ("sc", "Under the skin (SC)"),
          ("im", "Into a muscle (IM)"), ("iv", "Into a vein (IV)"), ("other", "Other")]


class ProductTemplate(models.Model):
    _inherit = "product.template"

    clinic_medicine = fields.Boolean(string="Medicine", help="Can be prescribed and dispensed in the Clinic app.")
    clinic_generic = fields.Char(string="Generic Name", help="Shown under the brand name on prescriptions.")

    @api.onchange("clinic_medicine")
    def _onchange_clinic_medicine(self):
        if self.clinic_medicine and not self._origin.id:
            self.update(storable_values(self.env))
            self.tracking = "lot"
            self.use_expiration_date = True


class ClinicPrescription(models.Model):
    _name = "clinic.prescription"
    _description = "Prescription"
    _inherit = ["clinic.signed.mixin"]
    _order = "date desc, id desc"
    _check_company_auto = True
    _clinic_sequence = ("name", "clinic.prescription")
    _clinic_locked_states = ("signed", "cancelled")

    name = fields.Char(string="Prescription No.", readonly=True, copy=False)
    patient_id = fields.Many2one("clinic.patient", string="Patient", required=True, ondelete="restrict", index=True, check_company=True)
    doctor_id = fields.Many2one("clinic.doctor", string="Doctor", required=True, ondelete="restrict", index=True, check_company=True,
                                default=lambda self: self.env["clinic.visit"]._default_doctor())
    company_id = fields.Many2one("res.company", string="Company", required=True, index=True, default=lambda self: self.env.company)
    visit_id = fields.Many2one("clinic.visit", string="Visit", ondelete="restrict", index=True, check_company=True,
                               groups="scidecs_clinic.group_clinic_nurse")
    admission_id = fields.Many2one("clinic.admission", string="Admission", ondelete="restrict", index=True, check_company=True,
                                   groups="scidecs_clinic.group_clinic_nurse")
    date = fields.Date(required=True, default=fields.Date.context_today)
    state = fields.Selection(string="Status", selection=[("draft", "Draft"), ("signed", "Signed"), ("cancelled", "Cancelled")], default="draft",
                             required=True, readonly=True, copy=False, index=True)
    signed_by_id = fields.Many2one("res.users", string="Signed By", readonly=True, copy=False)
    signed_on = fields.Datetime(readonly=True, copy=False)
    line_ids = fields.One2many("clinic.prescription.line", "prescription_id", string="Medicines", copy=True)
    advice = fields.Text(string="Advice to the Patient")
    dispense_ids = fields.One2many("clinic.dispense", "prescription_id", groups="scidecs_clinic.group_clinic_pharmacist")
    dispense_state = fields.Selection([("no", "Not dispensed"), ("part", "Partly dispensed"), ("full", "Dispensed")],
                                      string="Pharmacy", compute="_compute_dispense_state", store=True)
    age = fields.Char(related="patient_id.age")
    sex = fields.Selection(related="patient_id.sex")
    allergy_state = fields.Selection(related="patient_id.allergy_state")
    allergy_summary = fields.Char(related="patient_id.allergy_summary")

    @api.depends("name", "patient_id.name")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = "%s - %s" % (rec.name, rec.patient_id.name) if rec.name else rec.patient_id.name or ""

    @api.depends("line_ids.quantity", "line_ids.dispensed")
    def _compute_dispense_state(self):
        for rec in self:
            done = [float_compare(l.dispensed, l.quantity, precision_digits=3) >= 0 for l in rec.line_ids if l.quantity]
            some = any(l.dispensed > 0 for l in rec.line_ids)
            rec.dispense_state = "full" if done and all(done) else "part" if some else "no"

    @api.constrains("patient_id", "visit_id", "admission_id")
    def _check_same_patient(self):
        for rec in self.sudo():
            if rec.visit_id.patient_id - rec.patient_id or rec.admission_id.patient_id - rec.patient_id:
                raise ValidationError(self.env._("The visit or admission belongs to another patient."))

    def action_sign(self):
        for rec in self:
            rec._check_signer()
            if rec.state != "draft":
                raise UserError(self.env._("%s is not a draft.", rec.display_name))
            if not rec.line_ids:
                raise UserError(self.env._("Add at least one medicine to %s.", rec.display_name))
            rec.sudo().write({"state": "signed", "signed_by_id": self.env.uid, "signed_on": fields.Datetime.now()})
            rec._clinic_log("sign")
        return True

    def action_cancel(self):
        for rec in self:
            rec._check_signer()
            rec._clinic_lock()
            if rec.state == "cancelled":
                continue
            if rec.dispense_state != "no":
                raise UserError(self.env._("Medicines of %s were already dispensed. The pharmacy has to take them back first.", rec.display_name))
            rec.sudo().dispense_ids.filtered(lambda d: d.state == "draft").write({"state": "cancelled"})
            rec.sudo().write({"state": "cancelled"})
            rec._clinic_log("cancel")
        return True

    def action_dispense(self):
        """Open the draft for this prescription, or prepare one with batches that expire first."""
        self.ensure_one()
        if self.state != "signed":
            raise UserError(self.env._("Only a signed prescription can be dispensed."))
        dispense = self.dispense_ids.filtered(lambda d: d.state == "draft")[:1]
        if not dispense:
            if self.dispense_state == "full":
                raise UserError(self.env._("Everything on %s was already dispensed.", self.display_name))
            dispense = self.env["clinic.dispense"].create({
                "patient_id": self.patient_id.id, "prescription_id": self.id, "company_id": self.company_id.id})
            dispense.action_propose()
        return {"type": "ir.actions.act_window", "name": self.env._("Dispense"), "res_model": "clinic.dispense",
                "res_id": dispense.id, "view_mode": "form"}

    def action_print(self):
        self.ensure_one()
        return self.env.ref("scidecs_clinic.report_prescription").report_action(self)


class ClinicPrescriptionLine(models.Model):
    _name = "clinic.prescription.line"
    _description = "Prescribed Medicine"
    _inherit = "clinic.child.mixin"
    _order = "sequence, id"
    _clinic_parents = ("prescription_id",)

    prescription_id = fields.Many2one("clinic.prescription", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one("product.product", string="From Pharmacy", ondelete="restrict",
                                 domain="[('clinic_medicine', '=', True)]",
                                 help="Leave empty for a medicine that your pharmacy doesn't stock.")
    name = fields.Char(string="Medicine", compute="_compute_name", store=True, precompute=True, readonly=False,
                       required=True)
    generic = fields.Char(related="product_id.clinic_generic", string="Generic")
    dose = fields.Char(help="As the patient should read it, for example 1 tablet.")
    frequency = fields.Char(string="When", help="For example 1-0-1 after food.")
    route = fields.Selection(ROUTES, default="oral")
    days = fields.Integer()
    quantity = fields.Float(string="Quantity", digits=QTY_DIGITS, help="Total quantity to hand out, in the unit of the product.")
    instructions = fields.Char()
    dispense_line_ids = fields.One2many("clinic.dispense.line", "rx_line_id", groups="scidecs_clinic.group_clinic_pharmacist")
    dispensed = fields.Float(string="Handed Out", compute="_compute_dispensed", store=True, compute_sudo=True, digits=QTY_DIGITS)

    @api.depends("product_id")
    def _compute_name(self):
        for rec in self:
            rec.name = rec.product_id.name if rec.product_id else rec.name

    @api.depends("dispense_line_ids.quantity", "dispense_line_ids.dispense_id.state")
    def _compute_dispensed(self):
        for rec in self:
            rec.dispensed = sum(rec.dispense_line_ids.filtered(lambda l: l.dispense_id.state == "done").mapped("quantity"))

    @api.constrains("quantity", "days", "product_id")
    def _check_quantity(self):
        for rec in self:
            if rec.quantity < 0 or rec.days < 0:
                raise ValidationError(self.env._("Quantity and days can't be negative."))
            if rec.product_id and not rec.quantity:
                raise ValidationError(self.env._("Enter the quantity of %s, so the pharmacy knows how much to hand out.", rec.name))


class ClinicDispense(models.Model):
    _name = "clinic.dispense"
    _description = "Medicine Dispensing"
    _inherit = ["clinic.signed.mixin"]
    _order = "id desc"
    _check_company_auto = True
    _clinic_sequence = ("name", "clinic.dispense")
    _clinic_locked_states = ("done", "returned", "cancelled")
    _clinic_workflow_fields = ("state", "name", "done_on", "done_by_id", "picking_id", "return_picking_id")

    name = fields.Char(string="Dispense No.", readonly=True, copy=False)
    patient_id = fields.Many2one("clinic.patient", string="Patient", required=True, ondelete="restrict", index=True, check_company=True)
    prescription_id = fields.Many2one("clinic.prescription", string="Prescription", ondelete="restrict", index=True, check_company=True,
                                      domain="[('patient_id', '=', patient_id), ('state', '=', 'signed')]",
                                      help="Empty for a sale without a prescription.")
    company_id = fields.Many2one("res.company", string="Company", required=True, index=True, default=lambda self: self.env.company)
    state = fields.Selection(string="Status", selection=[("draft", "To Hand Out"), ("done", "Handed Out"), ("returned", "Taken Back"), ("cancelled", "Cancelled")],
                             default="draft", required=True, readonly=True, copy=False, index=True)
    done_on = fields.Datetime(string="Handed Out On", readonly=True, copy=False)
    done_by_id = fields.Many2one("res.users", string="Handed Out By", readonly=True, copy=False)
    line_ids = fields.One2many("clinic.dispense.line", "dispense_id", string="Medicines")
    missing = fields.Char(string="Not Available", readonly=True, copy=False)
    picking_id = fields.Many2one("stock.picking", string="Stock Transfer", readonly=True, copy=False, ondelete="restrict")
    return_picking_id = fields.Many2one("stock.picking", string="Return Transfer", readonly=True, copy=False, ondelete="restrict")
    currency_id = fields.Many2one(related="company_id.currency_id")
    amount = fields.Monetary(string="Total Before Tax", compute="_compute_amount", store=True)
    allergy_state = fields.Selection(related="patient_id.allergy_state")
    allergy_summary = fields.Char(related="patient_id.allergy_summary")

    @api.depends("line_ids.amount")
    def _compute_amount(self):
        for rec in self:
            rec.amount = sum(rec.line_ids.mapped("amount"))

    @api.depends("name", "patient_id.name")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = "%s - %s" % (rec.name, rec.patient_id.name) if rec.name else rec.patient_id.name or ""

    @api.constrains("patient_id", "prescription_id")
    def _check_same_patient(self):
        for rec in self:
            if rec.prescription_id and rec.prescription_id.patient_id != rec.patient_id:
                raise ValidationError(self.env._("The prescription belongs to another patient."))

    # ------------------------------------------------------------------ stock
    def _available(self, product, lot=False):
        """[(quant location, lot, free quantity)] that may be handed out: not expired, first to expire first."""
        self.ensure_one()
        location = self.company_id._clinic_location()[0]
        domain = [("product_id", "=", product.id), ("location_id", "child_of", location.id), ("quantity", ">", 0),
                  ("owner_id", "=", False)]
        if lot:
            domain.append(("lot_id", "=", lot.id))
        now = fields.Datetime.now()
        found = []
        for quant in self.env["stock.quant"].search(domain):
            free = quant.quantity - quant.reserved_quantity
            expiry = quant.lot_id.expiration_date
            if float_compare(free, 0, precision_digits=3) > 0:
                if not (expiry and expiry <= now) and (quant.lot_id or product.tracking not in BY_BATCH):
                    found.append((expiry or fields.Datetime.to_datetime("9999-12-31"), quant.in_date or now, quant.id, quant, free))
        return [(f[3].location_id, f[3].lot_id, f[4]) for f in sorted(found, key=lambda f: f[:3])]

    def _allocate(self, product, quantity, lot=False, used=None):
        """Split a quantity over batches; returns ([(location, lot, quantity)], missing quantity)."""
        used = {} if used is None else used
        parts = []
        for location, batch, free in self._available(product, lot):
            key = (product.id, location.id, batch.id)
            take = min(quantity, free - used.get(key, 0))
            if float_compare(take, 0, precision_digits=3) > 0:
                parts.append((location, batch, take))
                used[key] = used.get(key, 0) + take
                quantity -= take
            if float_is_zero(quantity, precision_digits=3):
                return parts, 0
        return parts, quantity

    def action_propose(self):
        """Fill the lines from the prescription with the batches that expire first."""
        self.ensure_one()
        if self.state != "draft" or not self.prescription_id:
            return True
        self.line_ids.unlink()
        used, missing, lines = {}, [], []
        for rx in self.prescription_id.line_ids:
            left = rx.quantity - rx.dispensed
            if not rx.product_id:
                missing.append(self.env._("%s (not stocked)", rx.name))
                continue
            if float_compare(left, 0, precision_digits=3) <= 0:
                continue
            if not is_stocked(rx.product_id):
                parts, short = [(None, self.env["stock.lot"], left)], 0
            else:
                parts, short = self._allocate(rx.product_id, left, used=used)
            batches = {}
            for _location, lot, qty in parts:
                batches[lot] = batches.get(lot, 0) + qty
            lines += [{"dispense_id": self.id, "rx_line_id": rx.id, "product_id": rx.product_id.id, "lot_id": lot.id,
                       "quantity": qty} for lot, qty in batches.items()]
            if short:
                missing.append("%s: %g %s" % (rx.name, short, rx.product_id.uom_id.name))
        self.env["clinic.dispense.line"].create(lines)
        self.missing = ", ".join(missing)
        return True

    def _check_lines(self):
        self.ensure_one()
        if not self.line_ids:
            raise UserError(self.env._("There is nothing to hand out."))
        if self.prescription_id:
            self.prescription_id._clinic_lock()
            if self.prescription_id.state != "signed":
                raise UserError(self.env._("The prescription is not signed or was cancelled."))
            for rx in self.line_ids.rx_line_id:
                lines = self.line_ids.filtered(lambda l: l.rx_line_id == rx)
                if rx.prescription_id != self.prescription_id or lines.product_id != rx.product_id:
                    raise UserError(self.env._("%s is not what the prescription says. Ask the doctor for a new prescription.", lines[0].product_id.name))
                if float_compare(sum(lines.mapped("quantity")) + rx.dispensed, rx.quantity, precision_digits=3) > 0:
                    raise UserError(self.env._(
                        "%(name)s: only %(left)g of the prescribed %(total)g are left to hand out.",
                        name=rx.name, left=max(rx.quantity - rx.dispensed, 0), total=rx.quantity))
        for line in self.line_ids:
            if line.quantity <= 0:
                raise UserError(self.env._("Enter a quantity for %s.", line.product_id.name))
            if line.product_id.tracking in BY_BATCH and not line.lot_id:
                raise UserError(self.env._("Choose a batch for %s.", line.product_id.name))
            if line.lot_id.expiration_date and line.lot_id.expiration_date <= fields.Datetime.now():
                raise UserError(self.env._("Batch %(lot)s of %(name)s has expired and can't be handed out.",
                                           lot=line.lot_id.name, name=line.product_id.name))

    def action_done(self):
        """Hand out: take the batches from stock and add the charges."""
        self.ensure_one()
        check_access(self, "write")
        self._clinic_lock()
        if self.state != "draft":
            raise UserError(self.env._("%s was already handled.", self.display_name))
        self._check_lines()
        used, moves = {}, []
        location = self.company_id._clinic_location()[0]
        for line in self.line_ids:
            if not is_stocked(line.product_id):
                moves.append((line.product_id, [(location, line.lot_id, line.quantity)]))
                continue
            parts, short = self._allocate(line.product_id, line.quantity, lot=line.lot_id, used=used)
            if short:
                raise UserError(self.env._(
                    "Not enough stock of %(name)s%(lot)s in %(location)s: %(short)g short.", name=line.product_id.name,
                    lot=" (%s)" % line.lot_id.name if line.lot_id else "", location=location.display_name, short=short))
            moves.append((line.product_id, parts))
        picking = self._transfer(moves)
        Charge = self.env["clinic.charge"].sudo()
        for line in self.line_ids:
            Charge.create({
                "patient_id": self.patient_id.id, "company_id": self.company_id.id, "kind": "pharmacy",
                "product_id": line.product_id.id, "name": line.product_id.display_name, "quantity": line.quantity,
                "price_unit": line.price_unit, "origin": self.name, "source_model": self._name, "source_id": self.id,
            })
        self.sudo().write({"state": "done", "done_on": fields.Datetime.now(), "done_by_id": self.env.uid, "picking_id": picking.id})
        return True

    def _transfer(self, moves, back_from=False):
        """Create and complete one stock transfer. ``moves``: [(product, [(stock location, lot, quantity)])].
        The transfer shows the dispense number only, because every stock user can open it."""
        warehouse = self.company_id._clinic_location()[1]
        location = self.company_id._clinic_location()[0]
        customers = self.env["stock.warehouse"].sudo()._get_partner_locations()[0]
        picking_type = warehouse.in_type_id if back_from else warehouse.out_type_id
        if not picking_type:
            raise UserError(self.env._("Set up a warehouse for %s first.", self.company_id.name))
        source, target = (customers, location) if back_from else (location, customers)
        picking = self.env["stock.picking"].create({
            "picking_type_id": picking_type.id, "location_id": source.id, "location_dest_id": target.id,
            "origin": self.name, "company_id": self.company_id.id,
        })
        uom_field = move_uom_field(self.env)
        for product, parts in moves:
            vals = {
                "product_id": product.id, "product_uom_qty": sum(p[2] for p in parts), uom_field: product.uom_id.id,
                "picking_id": picking.id, "location_id": source.id, "location_dest_id": target.id,
                "company_id": self.company_id.id,
            }
            if has_field(self.env, "stock.move", "name"):
                vals["name"] = product.display_name
            if back_from:
                vals["origin_returned_move_id"] = back_from.move_ids.filtered(lambda m: m.product_id == product)[:1].id
            move = self.env["stock.move"].create(vals)
            move._action_confirm(merge=False)
            move.move_line_ids.unlink()  # reserved by Odoo; the pharmacist's batches count
            for place, lot, quantity in parts:
                line = {
                    "move_id": move.id, "picking_id": picking.id, "product_id": product.id, "lot_id": lot.id, "quantity": quantity,
                    "location_id": source.id if back_from else place.id,
                    "location_dest_id": place.id if back_from else target.id, "company_id": self.company_id.id,
                }
                line["product_uom_id" if has_field(self.env, "stock.move.line", "product_uom_id") else "uom_id"] = product.uom_id.id
                self.env["stock.move.line"].create(line)
            move.picked = True
        picking._action_done()
        if picking.state != "done":
            raise UserError(self.env._("The stock transfer could not be completed."))
        return picking

    def action_return(self):
        """Take everything back into the same batches and take the charges off."""
        self.ensure_one()
        check_access(self, "write")
        self._clinic_lock()
        if self.state != "done":
            raise UserError(self.env._("Only medicines that were handed out can be taken back."))
        moves = [(move.product_id, [(line.location_id, line.lot_id, line.quantity) for line in move.move_line_ids])
                 for move in self.picking_id.move_ids]
        picking = self._transfer(moves, back_from=self.picking_id)
        self.env["clinic.charge"]._cancel_for(self)
        self.sudo().write({"state": "returned", "return_picking_id": picking.id})
        return True

    def action_cancel(self):
        check_access(self, "write")
        for rec in self:
            if rec.state != "draft":
                raise UserError(self.env._("Only a draft can be cancelled. Use Take Back for medicines that were handed out."))
        self.sudo().write({"state": "cancelled"})
        return True


class ClinicDispenseLine(models.Model):
    _name = "clinic.dispense.line"
    _description = "Dispensed Medicine"
    _inherit = "clinic.child.mixin"
    _clinic_parents = ("dispense_id",)

    dispense_id = fields.Many2one("clinic.dispense", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="dispense_id.company_id", store=True, index=True)
    rx_line_id = fields.Many2one("clinic.prescription.line", string="Prescribed As", ondelete="restrict", index=True, readonly=True)
    product_id = fields.Many2one("product.product", string="Medicine", required=True, ondelete="restrict",
                                 domain="[('clinic_medicine', '=', True)]")
    tracking = fields.Selection(related="product_id.tracking")
    lot_id = fields.Many2one("stock.lot", string="Batch", ondelete="restrict", domain="[('product_id', '=', product_id)]")
    expiration_date = fields.Datetime(related="lot_id.expiration_date", string="Expires")
    quantity = fields.Float(required=True, default=1, digits=QTY_DIGITS)
    uom_id = fields.Many2one(related="product_id.uom_id", string="Unit")
    how_to_use = fields.Char(string="How to Use", compute="_compute_how_to_use")
    currency_id = fields.Many2one(related="dispense_id.currency_id")
    price_unit = fields.Monetary(string="Price", compute="_compute_price_unit", store=True, readonly=False)
    amount = fields.Monetary(compute="_compute_amount", store=True)

    @api.depends("rx_line_id")
    def _compute_how_to_use(self):
        for rec in self:
            rx = rec.rx_line_id
            rec.how_to_use = ", ".join(filter(None, [rx.dose, rx.frequency, rx.days and self.env._("%s days", rx.days), rx.instructions]))

    @api.depends("product_id")
    def _compute_price_unit(self):
        for rec in self:
            rec.price_unit = rec.product_id.with_company(rec.dispense_id.company_id).lst_price

    @api.depends("quantity", "price_unit")
    def _compute_amount(self):
        for rec in self:
            rec.amount = (rec.currency_id or self.env.company.currency_id).round(rec.quantity * rec.price_unit)

    @api.constrains("quantity", "price_unit")
    def _check_values(self):
        for rec in self:
            if rec.quantity < 0 or rec.price_unit < 0:
                raise ValidationError(self.env._("Quantity and price can't be negative."))
