# -*- coding: utf-8 -*-
{
    "name": "Clinic & Hospital Manager",
    "summary": "Patients, appointments, visits, pharmacy, lab and billing",
    "description": """
Clinic & Hospital Manager
=========================
Patients, appointments, visits, pharmacy, lab and billing. Free, for Odoo 18, 19 and 20, Community and Enterprise.
""",
    "version": "19.0.1.0.0",
    "category": "Services",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-clinic-hospital",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["base", "mail", "product", "account", "stock", "hr"],
    "data": [
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
