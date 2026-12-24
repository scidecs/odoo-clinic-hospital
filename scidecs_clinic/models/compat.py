# -*- coding: utf-8 -*-
"""Small shims so one code base installs on Odoo 17, 18, 19 and 20."""
from odoo import models, release

ODOO_MAJOR = int(str(release.version_info[0]).split("~")[-1].split(".")[0])

# Odoo 19+ ignores ``_sql_constraints``; ``models.Constraint`` does not exist on
# Odoo 18. Both forms yield the same PostgreSQL constraint name.
HAS_CONSTRAINT = hasattr(models, "Constraint")

# ``type='json'`` is a deprecated alias of ``jsonrpc`` since Odoo 19.
JSON_ROUTE = "jsonrpc" if ODOO_MAJOR >= 19 else "json"


def sql_constraints(namespace, *specs):
    """Declare ``(key, definition, message)`` constraints in a model body."""
    if HAS_CONSTRAINT:
        for key, definition, message in specs:
            namespace["_%s" % key] = models.Constraint(definition, message)
    else:
        namespace["_sql_constraints"] = [tuple(spec) for spec in specs]


def has_field(env, model, field):
    return field in env[model]._fields


def has_group_field(env):
    """``groups_id`` on res.users was renamed ``group_ids`` in Odoo 19."""
    return "group_ids" if "group_ids" in env["res.users"]._fields else "groups_id"


def move_uom_field(env):
    """``product_uom`` on stock.move was renamed ``uom_id`` in Odoo 20."""
    return "product_uom" if "product_uom" in env["stock.move"]._fields else "uom_id"


# The decimal precision of quantities was renamed in Odoo 19.
QTY_DIGITS = "Product Unit" if ODOO_MAJOR >= 19 else "Product Unit of Measure"


def check_access(records, operation):
    """``check_access`` joined ``check_access_rights`` and ``check_access_rule`` in Odoo 18."""
    if hasattr(models.BaseModel, "check_access"):
        records.check_access(operation)
    else:
        records.check_access_rights(operation)
        records.check_access_rule(operation)


def storable_values(env):
    """Values of a stocked product; up to Odoo 17 it was a product type of its own."""
    if has_field(env, "product.template", "is_storable"):
        return {"type": "consu", "is_storable": True}
    return {"type": "product"}


def is_stocked(product):
    return product.is_storable if "is_storable" in product._fields else product.type == "product"


# Adding up unit prices or quantities of different things in a grouped list means nothing.
NO_SUM = {"aggregator" if ODOO_MAJOR >= 18 else "group_operator": False}
