# -*- coding: utf-8 -*-
from odoo import http
from odoo.http import request


class ClinicQueue(http.Controller):

    @http.route("/clinic/queue", type="http", auth="user")
    def queue(self, **_kw):
        """Waiting room screen: tokens and rooms only, never a name. Needs a signed-in user of the clinic."""
        env = request.env
        if not (env.user.has_group("scidecs_clinic.group_clinic_reception") or env.user.has_group("scidecs_clinic.group_clinic_nurse")):
            raise request.not_found()
        today = env.company._clinic_today()
        found = env["clinic.appointment"].search([
            ("company_id", "=", env.company.id), ("queue_date", "=", today), ("state", "in", ("arrived", "in_visit"))])
        rows = []
        for doctor in found.doctor_id.sorted("name"):
            mine = found.filtered(lambda a: a.doctor_id == doctor)
            waiting = mine.filtered(lambda a: a.state == "arrived").sorted(lambda a: a._queue_key())
            called = waiting.filtered("called_on")
            rows.append({
                "doctor": doctor.name, "room": doctor.room,
                "now": (called.sorted("called_on")[-1:] or mine.filtered(lambda a: a.state == "in_visit").sorted("called_on")[-1:]).token,
                "next": (waiting - called).mapped("token")[:4], "waiting": len(waiting),
            })
        response = request.render("scidecs_clinic.queue_screen", {"rows": rows, "company": env.company})
        response.headers["Cache-Control"] = "no-store"
        return response
