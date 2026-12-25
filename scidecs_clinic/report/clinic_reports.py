# -*- coding: utf-8 -*-
"""Print-outs of medical records. Every print is written to the access log, whichever button or menu was used."""
from odoo import _
from odoo import api, models
from odoo.exceptions import UserError

from ..models.compat import check_access


class ClinicReport(models.AbstractModel):
    _name = "clinic.report.mixin"
    _description = "Clinic print-out"

    _clinic_model = None
    _clinic_states = ()

    @api.model
    def _get_report_values(self, docids, data=None):
        docs = self.env[self._clinic_model].browse(docids).exists()
        check_access(docs, "read")
        for doc in docs:
            if doc.state not in self._clinic_states:
                raise UserError(_("%s can only be printed once it is signed or approved.", doc.display_name))
        docs._clinic_log("print")
        return {"doc_ids": docs.ids, "doc_model": self._clinic_model, "docs": docs}


class ReportPrescription(models.AbstractModel):
    _name = "report.scidecs_clinic.print_prescription"
    _inherit = "clinic.report.mixin"
    _description = "Prescription print-out"
    _clinic_model = "clinic.prescription"
    _clinic_states = ("signed",)


class ReportVisit(models.AbstractModel):
    _name = "report.scidecs_clinic.print_visit"
    _inherit = "clinic.report.mixin"
    _description = "Visit summary print-out"
    _clinic_model = "clinic.visit"
    _clinic_states = ("signed",)


class ReportLab(models.AbstractModel):
    _name = "report.scidecs_clinic.print_lab"
    _inherit = "clinic.report.mixin"
    _description = "Lab report print-out"
    _clinic_model = "clinic.lab.order"
    _clinic_states = ("approved",)


class ReportDischarge(models.AbstractModel):
    _name = "report.scidecs_clinic.print_discharge"
    _inherit = "clinic.report.mixin"
    _description = "Discharge summary print-out"
    _clinic_model = "clinic.admission"
    _clinic_states = ("discharged",)
