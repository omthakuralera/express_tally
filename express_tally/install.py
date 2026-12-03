"""Creates the role and custom fields the integration depends on."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from express_tally.send_tally import SYNC_DOCTYPES
from express_tally.utils import TALLY_ROLE


def setup():
    """Safe to run repeatedly. Fields that a site already has are not touched."""
    create_role()
    create_missing_fields()


def create_role():
    if not frappe.db.exists("Role", TALLY_ROLE):
        frappe.get_doc({"doctype": "Role", "role_name": TALLY_ROLE, "desk_access": 1}).insert(
            ignore_permissions=True
        )


def create_missing_fields():
    fields = {}

    for doctype in SYNC_DOCTYPES:
        wanted = [
            _field("is_synced", "Synced to Tally", "Data"),
            _field("sync_message", "Tally Sync Message", "Small Text"),
            _field("tally_ref", "Tally Reference", "Data", search_index=1),
        ]
        if doctype in ("Customer", "Supplier"):
            wanted.append(_field("company", "Company", "Link", options="Company", read_only=0))
        if doctype == "Stock Entry":
            wanted.append(_field("branch", "Branch", "Link", options="Branch", read_only=0))

        meta = frappe.get_meta(doctype)
        missing = [field for field in wanted if not meta.has_field(field["fieldname"])]
        if missing:
            fields[doctype] = missing

    if fields:
        create_custom_fields(fields)


def _field(fieldname, label, fieldtype, **extra):
    return {
        "fieldname": fieldname,
        "label": label,
        "fieldtype": fieldtype,
        "read_only": 1,
        "no_copy": 1,
        "print_hide": 1,
        "allow_on_submit": 1,
        **extra,
    }
