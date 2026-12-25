# -*- coding: utf-8 -*-
{
    "name": "Clinic & Hospital Manager",
    "summary": "Patients, appointments, visits, pharmacy, lab and billing",
    "description": """
Clinic & Hospital Manager
=========================
Patients, appointments, visits, pharmacy, lab and billing. Free, for Odoo 17, 18, 19 and 20, Community and Enterprise.
""",
    "version": "18.0.1.0.1",
    "category": "Services",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-clinic-hospital",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["base", "mail", "product", "account", "stock", "product_expiry"],
    "data": [
        "security/clinic_groups.xml",
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "data/clinic_data.xml",
        "report/clinic_reports.xml",
        "views/clinic_setup_views.xml",
        "views/clinic_patient_views.xml",
        "views/clinic_appointment_views.xml",
        "views/clinic_visit_views.xml",
        "views/clinic_pharmacy_views.xml",
        "views/clinic_lab_views.xml",
        "views/clinic_inpatient_views.xml",
        "views/clinic_billing_views.xml",
        "views/menus.xml",
        "views/clinic_menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "demo": ["demo/clinic_demo.xml"],
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
