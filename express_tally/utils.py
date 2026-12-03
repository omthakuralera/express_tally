"""Helpers shared by the inbound and outbound Tally endpoints."""

import hashlib
import json

import frappe
from frappe import _

TALLY_ROLE = "Tally Integration"

# Keys a client must never control, at any depth of a document.
PROTECTED_KEYS = {
    "name", "owner", "creation", "modified", "modified_by", "docstatus", "idx",
    "flags", "parent", "parenttype", "parentfield",
    "is_synced", "sync_message", "tally_ref",
}


def require_tally_role():
    # Not frappe.only_for: on Frappe 15 it skips the check while tests run.
    if frappe.session.user == "Administrator":
        return

    if not {TALLY_ROLE, "System Manager"} & set(frappe.get_roles()):
        frappe.throw(
            _("The {0} role is required").format(TALLY_ROLE), frappe.PermissionError
        )


def load_payload():
    try:
        payload = json.loads(frappe.request.data)
    except (TypeError, ValueError):
        frappe.throw(_("Request body is not valid JSON"))

    if not isinstance(payload, dict):
        frappe.throw(_("Request body must be a JSON object"))

    return payload


def load_records():
    require_tally_role()
    records = load_payload().get("data")

    if not isinstance(records, list):
        frappe.throw(_("'data' must be a list"))

    return records


def require(record, *keys):
    missing = [key for key in keys if record.get(key) in (None, "")]
    if missing:
        frappe.throw(_("Missing required value: {0}").format(", ".join(missing)))


def check_doctype(record, *allowed):
    if record.get("doctype") not in allowed:
        frappe.throw(
            _("Doctype {0} is not accepted by this endpoint").format(record.get("doctype")),
            frappe.PermissionError,
        )
    return record["doctype"]


def clean(value):
    """Copy of a client document with protected and private keys removed."""
    if isinstance(value, list):
        return [clean(row) for row in value]

    if not isinstance(value, dict):
        return value

    result = {}
    for key, item in value.items():
        key = key.strip()
        if key in PROTECTED_KEYS or key.startswith("_"):
            continue
        # Frappe assigns the doctype of child rows from the parent's metadata.
        result[key] = _clean_child_rows(item) if isinstance(item, list) else item

    return result


def _clean_child_rows(rows):
    cleaned = clean(rows)
    for row in cleaned:
        if isinstance(row, dict):
            row.pop("doctype", None)
    return cleaned


def new_doc_from_tally(record, tally_ref=None):
    data = clean(record)
    data["doctype"] = record["doctype"]
    doc = frappe.get_doc(data)
    # Stops the document being queued for export back to the Tally it came from.
    doc.flags.from_tally = True

    if doc.meta.has_field("tally_ref"):
        doc.tally_ref = tally_ref
    if doc.meta.has_field("is_synced"):
        doc.is_synced = "Yes"

    return doc


def make_ref(*parts):
    """Stable identifier for a Tally object, short enough for a Data field."""
    raw = json.dumps([str(part) for part in parts])
    return "tally-" + hashlib.sha256(raw.encode()).hexdigest()[:40]


def error_text(e):
    """Permission errors carry their explanation in a flag, not in the exception."""
    return str(e) or frappe.flags.error_message or e.__class__.__name__


def process_each(records, handler, describe):
    """Run handler on every record, each inside its own savepoint.

    A failing record is undone completely and reported; the others are kept.
    """
    response = []

    for index, record in enumerate(records):
        save_point = f"tally_record_{index}"
        frappe.db.savepoint(save_point)
        result = {}
        frappe.flags.error_message = None

        try:
            if not isinstance(record, dict):
                frappe.throw(_("Each record must be a JSON object"))
            result.update(describe(record))
            result.update(handler(record))
        except Exception as e:
            frappe.db.rollback(save_point=save_point)
            frappe.clear_messages()
            frappe.log_error(title="Express Tally import failed")
            if not result and isinstance(record, dict):
                result.update(describe(record))
            result["message"] = error_text(e)
            frappe.flags.error_message = None

        response.append(result)

    return {"status": True, "data": response}
