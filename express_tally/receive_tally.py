"""Endpoints Tally calls to create records in ERPNext.

These are insert-only: nothing that already exists is changed or deleted.
"""

import frappe
from frappe import _

from express_tally.utils import (
    check_doctype,
    error_text,
    load_records,
    make_ref,
    new_doc_from_tally,
    process_each,
    require,
)

VOUCHER_DOCTYPES = (
    "Sales Invoice",
    "Purchase Invoice",
    "Payment Entry",
    "Journal Entry",
    "Stock Entry",
)

SUCCESS = "Success"
ALREADY_EXISTS = "Already Exists"


# ---------------------------------------------------------------- masters

def _import_masters(doctype, name_field, tally_object, find_existing, before_insert=None):
    def describe(record):
        return {"name": record.get(name_field), "tally_object": tally_object}

    def handle(record):
        check_doctype(record, doctype)
        require(record, name_field)

        if find_existing(record):
            return {"message": ALREADY_EXISTS}

        if before_insert:
            before_insert(record)

        new_doc_from_tally(record).insert()
        return {"message": SUCCESS}

    return process_each(load_records(), handle, describe)


def _by_name(doctype, name_field):
    return lambda record: frappe.db.exists(doctype, record[name_field])


def _by_name_and_company(doctype, name_field):
    # Account and Warehouse names carry a company suffix, so match on the fields.
    def find(record):
        require(record, "company")
        return frappe.db.exists(
            doctype, {name_field: record[name_field], "company": record["company"]}
        )

    return find


@frappe.whitelist(methods=["POST"])
def customer_group():
    return _import_masters(
        "Customer Group", "customer_group_name", "Group",
        _by_name("Customer Group", "customer_group_name"),
    )


@frappe.whitelist(methods=["POST"])
def supplier_group():
    return _import_masters(
        "Supplier Group", "supplier_group_name", "Group",
        _by_name("Supplier Group", "supplier_group_name"),
    )


@frappe.whitelist(methods=["POST"])
def item_group():
    return _import_masters(
        "Item Group", "item_group_name", "Stock Group",
        _by_name("Item Group", "item_group_name"),
    )


@frappe.whitelist(methods=["POST"])
def warehouse():
    return _import_masters(
        "Warehouse", "warehouse_name", "Godown",
        _by_name_and_company("Warehouse", "warehouse_name"),
    )


@frappe.whitelist(methods=["POST"])
def account():
    return _import_masters(
        "Account", "account_name", "Ledger",
        _by_name_and_company("Account", "account_name"),
    )


@frappe.whitelist(methods=["POST"])
def account_group():
    """Create Tally's ledger groups as group accounts, so that ledgers find their parent."""

    def describe(record):
        return {"name": record.get("account_name"), "tally_object": "Group"}

    def handle(record):
        check_doctype(record, "Account")
        require(record, "account_name", "company")
        name, company = record["account_name"], record["company"]

        # A group the chart of accounts already has is reused where it is.
        existing = frappe.db.get_value(
            "Account", {"account_name": name, "company": company}, "is_group", as_dict=True
        )
        if existing:
            if existing.is_group:
                return {"message": ALREADY_EXISTS}
            frappe.throw(_("{0} exists in ERPNext as a ledger, not a group").format(name))

        frappe.get_doc({
            "doctype": "Account",
            "account_name": name,
            "company": company,
            "is_group": 1,
            "parent_account": _parent_of_group(record),
        }).insert()

        return {"message": SUCCESS}

    return process_each(_parents_first(load_records()), handle, describe)


def _tally_parent(record):
    """Parent group name as Tally sends it, or None for a primary group."""
    parent = "".join(c for c in str(record.get("tally_parent") or "") if c.isprintable()).strip()
    return None if parent.lower() in ("", "primary") else parent


def _parents_first(records):
    """Order a batch so that a group comes after its parent."""
    by_name = {
        str(r.get("account_name")).lower(): r for r in records if isinstance(r, dict)
    }
    ordered, seen = [], set()

    def add(record):
        if id(record) in seen:
            return
        seen.add(id(record))
        if isinstance(record, dict):
            parent = _tally_parent(record)
            if parent and parent.lower() in by_name:
                add(by_name[parent.lower()])
        ordered.append(record)

    for record in records:
        add(record)

    return ordered


def _parent_of_group(record):
    company = record["company"]
    parent = _tally_parent(record)

    if parent:
        found = frappe.db.get_value(
            "Account", {"account_name": parent, "company": company, "is_group": 1}
        )
        if not found:
            frappe.throw(_("Parent group {0} is not in ERPNext. Send it first").format(parent))
        return found

    # A Tally primary group goes under the ERPNext root of the same nature.
    require(record, "is_revenue", "is_deemed_positive")
    is_revenue = _yes(record["is_revenue"])
    is_debit = _yes(record["is_deemed_positive"])
    if is_revenue:
        root_type = "Expense" if is_debit else "Income"
    else:
        root_type = "Asset" if is_debit else "Liability"

    root = frappe.db.get_value(
        "Account",
        {"company": company, "root_type": root_type, "is_group": 1,
         "parent_account": ["is", "not set"]},
    )
    if not root:
        frappe.throw(_("{0} has no {1} root account").format(company, root_type))

    return root


def _yes(value):
    return str(value).strip().lower() in ("1", "yes", "true")


@frappe.whitelist(methods=["POST"])
def uom():
    return _import_masters("UOM", "uom_name", "Unit", _by_name("UOM", "uom_name"))


@frappe.whitelist(methods=["POST"])
def item():
    def find(record):
        return frappe.db.exists("Item", record.get("item_code") or record["item_name"])

    return _import_masters("Item", "item_name", "Stock Item", find, before_insert=_create_hsn)


def _create_hsn(record):
    code = record.get("gst_hsn_code")
    # The doctype belongs to india_compliance, which may not be installed.
    if not code or not frappe.db.exists("DocType", "GST HSN Code"):
        return

    if not frappe.db.exists("GST HSN Code", code):
        frappe.get_doc({"doctype": "GST HSN Code", "hsn_code": code}).insert()


# ---------------------------------------------------------------- parties

@frappe.whitelist(methods=["POST"])
def customer():
    return _import_parties("Customer", "customer_name", "Accounts Receivable", "Receivable")


@frappe.whitelist(methods=["POST"])
def supplier():
    return _import_parties("Supplier", "supplier_name", "Accounts Payable", "Payable")


def _import_parties(doctype, title_field, parent_account, account_type):
    # Tally sends the party code as "customer_code" for suppliers too.
    def describe(record):
        return {"name": record.get("customer_code"), "tally_object": "Ledger"}

    def handle(record):
        check_doctype(record, doctype)
        require(record, "customer_code", title_field)
        code = record["customer_code"]

        if frappe.db.exists(doctype, code):
            return {"message": ALREADY_EXISTS}

        ref = make_ref(record.get("company"), doctype, code)
        party = new_doc_from_tally(record, ref)
        party.insert(set_name=code)

        title = record[title_field]
        errors = _run_optional_steps({
            "Account": lambda: _create_party_account(record, title, parent_account, account_type),
            "Contact": lambda: _create_contact(record, party, title),
            "Address": lambda: _create_address(record, party),
        })

        if errors:
            return {"message": "Saved with errors - " + "; ".join(errors)}

        return {"message": SUCCESS}

    return process_each(load_records(), handle, describe)


def _run_optional_steps(steps):
    """The party is kept if one of these fails, but the failure is reported."""
    errors = []

    for label, step in steps.items():
        save_point = f"tally_step_{label.lower()}"
        frappe.db.savepoint(save_point)
        try:
            step()
        except Exception as e:
            frappe.db.rollback(save_point=save_point)
            frappe.clear_messages()
            frappe.log_error(title=f"Express Tally {label} import failed")
            errors.append(f"{label}: {error_text(e)}")
            frappe.flags.error_message = None

    return errors


def _create_party_account(record, title, parent_account, account_type):
    company = record.get("company")
    if not company:
        return

    if frappe.db.exists("Account", {"account_name": title, "company": company}):
        return

    abbr, currency = frappe.db.get_value("Company", company, ["abbr", "default_currency"])

    frappe.get_doc({
        "doctype": "Account",
        "company": company,
        "account_name": title,
        "account_currency": currency,
        "parent_account": f"{parent_account} - {abbr}",
        "account_type": account_type,
    }).insert()


def _create_contact(record, party, title):
    person = record.get("ledgercontact")
    email = record.get("email")
    mobile = record.get("ledgermobile")

    if not (person or email or mobile):
        return

    contact = frappe.get_doc({
        "doctype": "Contact",
        "first_name": person or title,
        "status": "Passive",
        "is_primary_contact": 1,
        "is_billing_contact": 1,
        "links": [{"link_doctype": party.doctype, "link_name": party.name}],
    })
    if email:
        contact.append("email_ids", {"email_id": email, "is_primary": 1})
    if mobile:
        contact.append(
            "phone_nos", {"phone": mobile, "is_primary_phone": 1, "is_primary_mobile_no": 1}
        )

    contact.insert()


def _create_address(record, party):
    lines = [record.get(f"address{n}") or "" for n in range(1, 5)]
    gstin = record.get("gstin") or record.get("partygstin")

    if not (any(lines) or record.get("city") or record.get("pincode") or gstin):
        return

    frappe.get_doc({
        "doctype": "Address",
        "address_title": party.name,
        "address_type": "Billing",
        "address_line1": " ".join(filter(None, lines[:2])),
        "address_line2": " ".join(filter(None, lines[2:])),
        "city": record.get("city"),
        "state": record.get("state"),
        "country": record.get("country"),
        "pincode": record.get("pincode"),
        "gstin": gstin,
        "gst_state": record.get("state"),
        "gst_state_number": record.get("state_code"),
        "tax_category": record.get("tax_category"),
        "is_primary_address": 1,
        "is_shipping_address": 1,
        "links": [{"link_doctype": party.doctype, "link_name": party.name}],
    }).insert()


# ---------------------------------------------------------------- opening bills

@frappe.whitelist(methods=["POST"])
def customer_opening():
    return _import_openings("Sales Invoice", "customer", "debit_to",
                            "against_income_account", "income_account")


@frappe.whitelist(methods=["POST"])
def supplier_opening():
    return _import_openings("Purchase Invoice", "supplier", "credit_to",
                            "against_expense_account", "expense_account")


def _import_openings(doctype, party_field, party_account_field, against_field, item_account_field):
    bills = []
    for group in load_records():
        rows = group.get("bills") if isinstance(group, dict) else None
        if not isinstance(rows, list):
            frappe.throw(_("Each record in 'data' must have a list of 'bills'"))
        bills.extend(rows)

    def describe(bill):
        return {"name": bill.get(party_field), "tally_object": "Ledger",
                "bill_name": bill.get("bill_name")}

    def handle(bill):
        require(bill, "bill_name", party_field, "company", "amount", "posting_date")
        party, bill_name, company = bill[party_field], bill["bill_name"], bill["company"]
        ref = make_ref(company, doctype, "opening", party, bill_name)

        existing = _find_opening(doctype, party_field, ref, company, party, bill_name)
        if existing:
            return _report_existing_opening(existing, bill)

        party_type = party_field.title()
        if not frappe.db.exists(party_type, party):
            frappe.throw(_("{0} {1} is not in ERPNext. Send it first").format(party_type, party))

        # Bill references repeat across parties. Never reuse a taken name.
        name = bill_name
        if frappe.db.exists(doctype, name):
            name = f"{bill_name}-{party}"
        if frappe.db.exists(doctype, name):
            frappe.throw(_("{0} {1} already exists and belongs to something else").format(doctype, name))

        invoice = new_doc_from_tally(
            _opening_invoice(bill, doctype, party_field, party_account_field,
                             against_field, item_account_field),
            ref,
        )
        invoice.flags.ignore_mandatory = True
        invoice.insert(set_name=name)
        invoice.submit()

        return {"message": SUCCESS, "docname": invoice.name}

    return process_each(bills, handle, describe)


def _find_opening(doctype, party_field, ref, company, party, bill_name):
    fields = ["name", "docstatus", "grand_total"]

    if frappe.db.has_column(doctype, "tally_ref"):
        found = frappe.db.get_all(
            doctype, filters={"tally_ref": ref}, fields=fields, order_by="docstatus asc", limit=1
        )
        if found:
            return found[0]

    # Bills imported before tally_ref existed were named after the bill.
    found = frappe.db.get_all(
        doctype,
        filters={"name": bill_name, "company": company, party_field: party, "is_opening": "Yes"},
        fields=fields,
        limit=1,
    )
    return found[0] if found else None


def _report_existing_opening(existing, bill):
    result = {"docname": existing.name, "message": ALREADY_EXISTS}

    if existing.docstatus == 2:
        result["message"] = _("{0} is cancelled in ERPNext and was not re-created").format(existing.name)
    elif abs(frappe.utils.flt(existing.grand_total) - frappe.utils.flt(bill["amount"])) > 0.01:
        result["message"] = _("{0} exists with amount {1}, Tally sent {2}. Not changed").format(
            existing.name, existing.grand_total, bill["amount"]
        )

    return result


def _opening_invoice(bill, doctype, party_field, party_account_field, against_field,
                     item_account_field):
    amount = frappe.utils.flt(bill["amount"])
    is_return = frappe.utils.cint(bill.get("is_return"))
    qty = -1 if is_return else 1
    due_date = bill.get("due_date") or bill["posting_date"]

    invoice = {
        "doctype": doctype,
        "remarks": bill["bill_name"],
        party_field: bill[party_field],
        f"{party_field}_name": bill[party_field],
        "company": bill["company"],
        "set_posting_time": 1,
        "posting_date": bill["posting_date"],
        "due_date": due_date,
        party_account_field: bill.get(party_account_field),
        "is_opening": "Yes",
        "is_return": is_return,
        "grand_total": amount,
        against_field: bill.get(against_field),
        "disable_rounded_total": 1,
        "items": [{
            "item_name": "Opening Invoice Item",
            "description": "Opening Invoice Item",
            "qty": qty,
            "stock_uom": "Nos",
            "uom": "Nos",
            "conversion_factor": 1,
            "stock_qty": qty,
            "rate": abs(amount),
            "amount": amount,
            item_account_field: bill.get(against_field),
        }],
    }

    if doctype == "Sales Invoice":
        invoice["payment_schedule"] = [{
            "due_date": due_date,
            "invoice_portion": 100,
            "payment_amount": amount,
            "outstanding": amount,
            "paid_amount": 0,
            "base_payment_amount": amount,
        }]

    return invoice


# ---------------------------------------------------------------- vouchers

@frappe.whitelist(methods=["POST"])
def voucher():
    def describe(record):
        return {"name": record.get("tally_masterid"), "tally_object": "voucher"}

    def handle(record):
        doctype = check_doctype(record, *VOUCHER_DOCTYPES)
        require(record, "company", "tally_masterid")

        docstatus = frappe.utils.cint(record.get("docstatus"))
        if docstatus not in (0, 1):
            frappe.throw(_("docstatus must be 0 or 1"))

        ref = make_ref(record["company"], doctype,
                       record.get("tally_guid") or record["tally_masterid"])

        existing = _find_voucher(doctype, ref, record)
        if existing:
            return {"message": ALREADY_EXISTS, "docname": existing}

        doc = new_doc_from_tally(record, ref)
        doc.insert(set_name=_voucher_name(doctype, record))
        if docstatus == 1:
            doc.submit()

        return {"message": SUCCESS, "docname": doc.name}

    return process_each(load_records(), handle, describe)


def _find_voucher(doctype, ref, record):
    has_ref = frappe.db.has_column(doctype, "tally_ref")

    if has_ref:
        found = frappe.db.get_all(
            doctype, filters={"tally_ref": ref}, pluck="name", order_by="docstatus asc", limit=1
        )
        if found:
            return found[0]

    # The name Tally remembers from an earlier sync.
    known = record.get("webstatus_docname")
    if not known or known == "NA":
        return None

    filters = {"name": known, "company": record["company"]}
    if has_ref:
        filters["tally_ref"] = ["is", "not set"]

    return frappe.db.exists(doctype, filters)


def _voucher_name(doctype, record):
    """Tally voucher number if free, otherwise made unique with the master id."""
    number = record.get("tally_voucherno")
    if not number:
        return None

    if not frappe.db.exists(doctype, number):
        return number

    _stop_on_possible_duplicate(doctype, number, record)

    name = f"{number}-{record['tally_masterid']}"
    if frappe.db.exists(doctype, name):
        frappe.throw(_("{0} {1} already exists").format(doctype, name))

    return name


def _stop_on_possible_duplicate(doctype, number, record):
    """A record with no tally_ref but matching details may be this same voucher."""
    meta = frappe.get_meta(doctype)
    if not meta.has_field("tally_ref"):
        return

    filters = {"name": number, "company": record["company"], "tally_ref": ["is", "not set"]}
    for field in ("posting_date", "customer", "supplier", "party"):
        if meta.has_field(field) and record.get(field):
            filters[field] = record[field]

    if "posting_date" in filters and frappe.db.exists(doctype, filters):
        frappe.throw(
            _("Possible duplicate of {0} {1}. Check it in ERPNext before importing").format(doctype, number)
        )
