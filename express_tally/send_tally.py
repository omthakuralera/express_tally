"""Endpoints that hand ERPNext records to Tally, and track what has been synced.

Every read applies the calling user's ERPNext permissions.
"""

import frappe
from frappe import _

from express_tally.utils import load_payload, require, require_tally_role

SYNC_DOCTYPES = (
    "Customer",
    "Supplier",
    "Sales Invoice",
    "Purchase Invoice",
    "Payment Entry",
    "Journal Entry",
    "Stock Entry",
)

BATCH_SIZE = 100


def _request(*required):
    require_tally_role()
    payload = load_payload()
    require(payload, *required)
    return payload


def _pending(doctype, fields, filters):
    """Oldest unsynced records the user is allowed to read."""
    frappe.has_permission(doctype, "read", throw=True)

    columns = frappe.get_meta(doctype).get_valid_columns()

    return frappe.get_list(
        doctype,
        fields=[field for field in fields if field in columns],
        filters={**filters, "is_synced": ["!=", "Yes"]},
        order_by="creation asc",
        limit_page_length=BATCH_SIZE,
    )


def _full_doc(doctype, name):
    doc = frappe.get_doc(doctype, name)
    doc.check_permission("read")
    doc.apply_fieldlevel_read_permissions()
    return doc


def _with_documents(rows, doctype, key):
    for row in rows:
        row[key] = _full_doc(doctype, row["name"])
    return rows


def _linked(doctype, party_type, party_name, order_field):
    """Preferred Address or Contact of a party, if the user may read it."""
    names = frappe.db.get_all(
        "Dynamic Link",
        filters={"parenttype": doctype, "link_doctype": party_type, "link_name": party_name},
        pluck="parent",
    )
    if not names:
        return None

    preferred = frappe.db.get_all(
        doctype,
        filters={"name": ["in", names]},
        pluck="name",
        order_by=f"{order_field} desc, creation asc",
        limit=1,
    )
    if not preferred or not frappe.has_permission(doctype, "read", doc=preferred[0]):
        return None

    return _full_doc(doctype, preferred[0])


@frappe.whitelist(methods=["POST"])
def customer():
    payload = _request("company")
    customers = _pending(
        "Customer",
        ["name", "customer_name", "company", "customer_primary_address", "gst_category",
         "modified", "tax_id", "email_id", "mobile_no", "pan", "first_name", "is_synced"],
        {"company": payload["company"]},
    )

    for row in customers:
        primary = row.get("customer_primary_address")
        if primary and frappe.has_permission("Address", "read", doc=primary):
            row["taddress"] = _full_doc("Address", primary)
        else:
            row["taddress"] = _linked("Address", "Customer", row["name"], "is_primary_address") or {}

    return customers


@frappe.whitelist(methods=["POST"])
def supplier():
    payload = _request("company")
    suppliers = _pending(
        "Supplier",
        ["name", "supplier_name", "company", "gst_category", "modified", "is_synced"],
        {"company": payload["company"]},
    )

    for row in suppliers:
        row["taddress"] = _linked("Address", "Supplier", row["name"], "is_primary_address") or {}

        contact = _linked("Contact", "Supplier", row["name"], "is_primary_contact")
        if contact:
            row["email_id"] = contact.email_id
            row["mobile_no"] = contact.mobile_no
            row["first_name"] = contact.first_name

    return suppliers


@frappe.whitelist(methods=["POST"])
def journal():
    payload = _request("company")
    rows = _pending(
        "Journal Entry",
        ["name", "posting_date", "docstatus", "company", "voucher_type", "cheque_no",
         "cheque_date", "user_remark", "amended_from"],
        {"company": payload["company"], "docstatus": ["in", [1, 2]], "is_opening": "No"},
    )
    return _with_documents(rows, "Journal Entry", "treferences")


@frappe.whitelist(methods=["POST"])
def purchase():
    payload = _request("company")
    rows = _pending(
        "Purchase Invoice",
        ["name", "posting_date", "docstatus", "company", "base_grand_total", "base_net_total",
         "base_rounded_total", "rounding_adjustment", "modified", "is_return", "supplier",
         "supplier_name"],
        {"company": payload["company"], "docstatus": ["in", [1, 2]]},
    )
    return _with_documents(rows, "Purchase Invoice", "tpurchaseinvoice")


@frappe.whitelist(methods=["POST"])
def sales():
    payload = _request("company", "date")
    rows = _pending(
        "Sales Invoice",
        ["name", "posting_date", "docstatus", "company", "base_grand_total", "base_net_total",
         "base_rounded_total", "rounding_adjustment", "modified", "is_return", "customer",
         "customer_name"],
        {"company": payload["company"], "docstatus": ["in", [1, 2]],
         "posting_date": [">=", payload["date"]]},
    )
    return _with_documents(rows, "Sales Invoice", "tsalesinvoice")


@frappe.whitelist(methods=["POST"])
def payments():
    payload = _request("company")
    rows = _pending(
        "Payment Entry",
        ["name", "posting_date", "docstatus", "company", "party", "party_name", "paid_to",
         "paid_amount", "remarks", "payment_type", "paid_from"],
        {"company": payload["company"], "docstatus": ["in", [1, 2]]},
    )
    return _with_documents(rows, "Payment Entry", "treferences")


@frappe.whitelist(methods=["POST"])
def stock_journals():
    payload = _request("company", "branch")
    branches = [branch.strip() for branch in payload["branch"].split(",") if branch.strip()]
    rows = _pending(
        "Stock Entry",
        ["name", "posting_date", "docstatus", "company", "branch", "amended_from",
         "naming_series", "remarks", "total_amount", "to_warehouse", "from_warehouse"],
        {"company": payload["company"], "branch": ["in", branches], "docstatus": ["in", [1, 2]]},
    )
    return _with_documents(rows, "Stock Entry", "tstockjournal")


@frappe.whitelist(methods=["POST"])
def customer_update():
    """Mark records as synced. The user needs write permission on each one."""
    payload = _request("request_type", "data")
    doctype = payload["request_type"]

    if doctype not in SYNC_DOCTYPES:
        frappe.throw(_("Doctype {0} cannot be marked as synced").format(doctype), frappe.PermissionError)

    # Check every record before changing any of them.
    names = []
    for row in payload["data"]:
        doc = frappe.get_doc(doctype, row.get("docname"))
        doc.check_permission("write")
        names.append(doc.name)

    for name in names:
        frappe.db.set_value(
            doctype, name, {"is_synced": "Yes", "sync_message": "Success"}, update_modified=False
        )

    return {"status": True, "data": names}


def update_tally_flag(doc, method=None):
    """doc_events hook: queue a record for export after it changes in ERPNext.

    Records that came from Tally are left alone so they are not sent back to it.
    """
    if doc.flags.from_tally or doc.get("tally_ref") or not doc.meta.has_field("is_synced"):
        return

    doc.db_set({"is_synced": "No", "sync_message": ""}, update_modified=False)
