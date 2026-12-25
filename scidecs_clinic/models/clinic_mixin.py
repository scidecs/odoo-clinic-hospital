# -*- coding: utf-8 -*-
"""Shared behaviour: sequences, row locks, the access log and freezing of signed records.

Workflow fields (state, signature, links to stock and invoices) and signed records can only change
through the methods of this app, which check the user first and then write with ``sudo()``. A context key
would not do: anyone can send one over RPC, while nobody can send ``sudo``.
"""
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL

from .compat import check_access, check_domain_fields

CHATTER = ("message_", "activity_", "website_message_ids", "rating_")
LOG_AGAIN_AFTER = timedelta(minutes=15)


class ClinicLockMixin(models.AbstractModel):
    _name = "clinic.lock.mixin"
    _description = "Clinic: row lock and numbering"

    _clinic_sequence = None
    clinic_lock = fields.Integer(copy=False, default=0, string="Lock Counter")

    def _clinic_lock(self):
        """Serialise work on these rows. Two transactions that read the same calendar, bed or queue at the same
        time would both see it free; changing the row makes PostgreSQL refuse the second one, and Odoo repeats it."""
        if self.ids:
            self.env.cr.execute(SQL(
                "UPDATE %s SET clinic_lock = COALESCE(clinic_lock, 0) + 1 WHERE id IN %s",
                SQL.identifier(self._table), tuple(sorted(self.ids))))

    @api.model_create_multi
    def create(self, vals_list):
        if self._clinic_sequence:
            field, code = self._clinic_sequence
            for vals in vals_list:
                if not vals.get(field):
                    vals[field] = self.env["ir.sequence"].sudo().next_by_code(code)
        return super().create(vals_list)


class ClinicLogMixin(models.AbstractModel):
    _name = "clinic.log.mixin"
    _description = "Clinic: access log"

    # Put this invisible field in a form view: reading it means that someone opened the record.
    clinic_opened = fields.Boolean(compute="_compute_clinic_opened", string="Opened")

    def _compute_clinic_opened(self):
        self.clinic_opened = True

    def _clinic_patient(self):
        self.ensure_one()
        return self if self._name == "clinic.patient" else self.patient_id

    def _clinic_log(self, kind, detail=False):
        Log = self.env["clinic.access.log"].sudo()
        label = self.env["ir.model"]._get(self._name).name
        for rec in self:
            if kind == "open" and Log.search_count([
                ("kind", "=", "open"), ("user_id", "=", self.env.uid), ("res_model", "=", self._name),
                ("res_id", "=", rec.id), ("date", ">=", fields.Datetime.now() - LOG_AGAIN_AFTER),
            ], limit=1):
                continue
            su = rec.sudo()
            Log.create({
                "kind": kind, "user_id": self.env.uid, "res_model": self._name, "res_id": rec.id,
                "model_label": label, "name": su.display_name, "detail": detail,
                "patient_id": su._clinic_patient().id, "company_id": su.company_id.id,
            })

    @api.model
    def _search(self, domain, *args, **kwargs):
        check_domain_fields(self, domain)
        return super()._search(domain, *args, **kwargs)

    def web_read(self, specification):
        if len(self) == 1 and self.id and "clinic_opened" in specification and not self.env.su:
            check_access(self, "read")
            self._clinic_log("open")
        return super().web_read(specification)
    web_read._readonly = False  # it writes the log, so never on a read-only database cursor

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._clinic_log("create")
        return records

    def write(self, vals):
        res = super().write(vals)
        names = [k for k in vals if k in self._fields and k != "clinic_lock" and not k.startswith(CHATTER)]
        if names:
            labels = [self._fields[k]._description_string(self.env) for k in sorted(names)]
            self._clinic_log("change", ", ".join(labels)[:500])
        return res


class ClinicSignedMixin(models.AbstractModel):
    _name = "clinic.signed.mixin"
    _inherit = ["clinic.lock.mixin", "clinic.log.mixin"]
    _description = "Clinic: record that is frozen once signed"

    _clinic_locked_states = ()
    _clinic_workflow_fields = ("state", "name", "signed_by_id", "signed_on")
    _clinic_fixed_fields = ("patient_id", "company_id")

    def _clinic_is_locked(self):
        self.ensure_one()
        return self.state in self._clinic_locked_states

    @api.model
    def _clinic_check_workflow(self, names):
        guarded = [n for n in names if n in self._clinic_workflow_fields]
        if guarded:
            raise UserError(self.env._(
                "%s can only be changed with the buttons on the form.",
                ", ".join(self._fields[n]._description_string(self.env) for n in guarded)))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                # The web client sends the default of read-only fields it shows; anything else is refused.
                defaults = self.default_get([n for n in vals if n in self._clinic_workflow_fields and n != "name"])
                for name in list(vals):
                    if name == "name" and "name" in self._clinic_workflow_fields:
                        vals.pop(name)
                    elif name in self._clinic_workflow_fields and (
                            not vals[name] or vals[name] == defaults.get(name)):
                        vals.pop(name)
                self._clinic_check_workflow(vals)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            names = [n for n in vals if not n.startswith(CHATTER)]
            if names:
                self._clinic_check_workflow(names)
                for rec in self:
                    if rec._clinic_is_locked():
                        raise UserError(self.env._(
                            "%s is signed or closed and can't be changed. Add a note to it instead.", rec.display_name))
                    for name in self._clinic_fixed_fields:
                        if name in vals and rec[name] and rec[name].id != vals[name]:
                            raise UserError(self.env._(
                                "The patient and the company of %s can't be changed. Cancel it and create a new one.",
                                rec.display_name))
        return super().write(vals)

    def _check_signer(self):
        check_access(self, "write")
        for rec in self:
            if not self.env.user.has_group("scidecs_clinic.group_clinic_doctor"):
                raise UserError(self.env._("Only a doctor can do this."))
            if rec.doctor_id.user_id and rec.doctor_id.user_id != self.env.user:
                raise UserError(self.env._(
                    "This record belongs to %s. Only that doctor can sign it.", rec.doctor_id.name))

    @api.ondelete(at_uninstall=False)
    def _clinic_never_delete(self):
        raise UserError(self.env._("Medical records can't be deleted. Cancel the record instead."))


class ClinicChildMixin(models.AbstractModel):
    _name = "clinic.child.mixin"
    _description = "Clinic: line of a record that can be signed"

    _clinic_parents = ()

    def _clinic_check_parent(self, what=False):
        if self.env.su:
            return
        for rec in self:
            for name in self._clinic_parents:
                parent = rec[name]
                if parent and parent._clinic_is_locked():
                    raise UserError(self.env._(
                        "%s is signed or closed and can't be changed. Add a note to it instead.", parent.display_name))
                if parent and what and "clinic_opened" in parent._fields:
                    parent._clinic_log("change", "%s: %s" % (self.env["ir.model"]._get(self._name).name, what))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._clinic_check_parent(self.env._("added"))
        return records

    def write(self, vals):
        self._clinic_check_parent()
        res = super().write(vals)
        self._clinic_check_parent(self.env._("changed"))
        return res

    @api.ondelete(at_uninstall=False)
    def _clinic_unlink_parent(self):
        self._clinic_check_parent(self.env._("removed"))


class ClinicAccessLog(models.Model):
    _name = "clinic.access.log"
    _description = "Patient Record Access"
    _order = "id desc"

    date = fields.Datetime(required=True, default=fields.Datetime.now, index=True, readonly=True)
    user_id = fields.Many2one("res.users", string="User", required=True, ondelete="restrict", index=True, readonly=True)
    kind = fields.Selection([
        ("open", "Opened"), ("create", "Created"), ("change", "Changed"), ("sign", "Signed"),
        ("cancel", "Cancelled"), ("print", "Printed"),
    ], string="Action", required=True, readonly=True)
    patient_id = fields.Many2one("clinic.patient", string="Patient", ondelete="restrict", index=True, readonly=True)
    model_label = fields.Char(string="Record Type", readonly=True)
    name = fields.Char(string="Record", readonly=True)
    detail = fields.Char(string="What Changed", readonly=True)
    res_model = fields.Char(string="Model", index=True, readonly=True)
    res_id = fields.Many2oneReference(model_field="res_model", string="Record ID", index=True, readonly=True)
    company_id = fields.Many2one("res.company", string="Company", index=True, readonly=True)


class IrAttachment(models.Model):
    _inherit = "ir.attachment"

    @api.ondelete(at_uninstall=False)
    def _clinic_keep_signed_files(self):
        """Files of a signed visit, stay or lab report are part of the record."""
        for att in self.sudo():
            if att.res_id and att.res_model in ("clinic.visit", "clinic.admission", "clinic.lab.order"):
                record = self.env[att.res_model].sudo().browse(att.res_id).exists()
                if record and record._clinic_is_locked():
                    raise UserError(self.env._("%s is signed: its files can't be deleted.", record.display_name))
