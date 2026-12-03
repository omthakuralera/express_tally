"""Integration tests. Need a test site with ERPNext set up and at least one company.

    bench --site <test site> run-tests --app express_tally

They import and cancel accounting documents, so do not run them on a live site.
"""

import json

import frappe
from frappe.utils import today

from express_tally import receive_tally, send_tally

try:
    from frappe.tests import IntegrationTestCase
except ImportError:  # Frappe 15
    from frappe.tests.utils import FrappeTestCase as IntegrationTestCase

TALLY_USER = "tally.bot@example.com"
PLAIN_USER = "plain.user@example.com"
ROLE_ONLY_USER = "role.only@example.com"


def call(method, payload):
    frappe.local.request = frappe._dict(data=json.dumps(payload).encode())
    return method()


def send(method, *records):
    return call(method, {"data": list(records)})["data"]


def make_user(email, roles):
    if frappe.db.exists("User", email):
        return
    user = frappe.get_doc({
        "doctype": "User", "email": email, "first_name": email.split("@")[0],
        "send_welcome_email": 0,
    }).insert(ignore_permissions=True)
    user.add_roles(*roles)


class TestExpressTally(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = frappe.db.get_value("Company", {}, "name")
        cls.abbr = frappe.db.get_value("Company", cls.company, "abbr")
        make_user(TALLY_USER, [
            "Tally Integration", "System Manager", "Accounts Manager", "Accounts User",
            "Sales Manager", "Sales Master Manager", "Purchase Manager",
            "Purchase Master Manager", "Stock Manager", "Item Manager",
        ])
        make_user(PLAIN_USER, ["Accounts User", "Sales User"])
        make_user(ROLE_ONLY_USER, ["Tally Integration"])

    def setUp(self):
        frappe.set_user(TALLY_USER)

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback()

    # ------------------------------------------------------------ helpers

    def account(self, name):
        return f"{name} - {self.abbr}"

    def party(self, doctype="Customer", code="C001", name="Asha Stores", **extra):
        title = "customer_name" if doctype == "Customer" else "supplier_name"
        group = "customer_group" if doctype == "Customer" else "supplier_group"
        return {
            "doctype": doctype, "customer_code": code, title: name, "company": self.company,
            group: frappe.db.get_value(f"{doctype} Group", {"is_group": 0}, "name"),
            **extra,
        }

    def bill(self, party, bill_name="1", amount=500):
        return {
            "bill_name": bill_name, "customer": party, "company": self.company,
            "posting_date": today(), "due_date": today(), "amount": amount, "is_return": 0,
            "debit_to": self.account("Debtors"),
            "against_income_account": self.account("Temporary Opening"),
        }

    def opening(self, *bills):
        return send(receive_tally.customer_opening, {"bills": list(bills)})

    def journal(self, masterid="900", number="JV-1", amount=100, **extra):
        return {
            "doctype": "Journal Entry", "company": self.company, "posting_date": today(),
            "voucher_type": "Journal Entry", "tally_masterid": masterid,
            "tally_voucherno": number, "webstatus_docname": "NA",
            "accounts": [
                {"account": self.account("Cash"), "debit_in_account_currency": amount},
                {"account": self.account("Temporary Opening"), "credit_in_account_currency": amount},
            ],
            **extra,
        }

    def pending_journals(self):
        return [row["name"] for row in call(send_tally.journal, {"company": self.company})]

    def erp_journal(self):
        data = self.journal()
        for key in ("tally_masterid", "tally_voucherno", "webstatus_docname"):
            del data[key]
        return frappe.get_doc(data).insert()

    # ------------------------------------------------------------ setup

    def test_setup_creates_role_and_fields(self):
        self.assertTrue(frappe.db.exists("Role", "Tally Integration"))
        for doctype in send_tally.SYNC_DOCTYPES:
            for field in ("is_synced", "sync_message", "tally_ref"):
                self.assertTrue(frappe.get_meta(doctype).has_field(field), f"{doctype}.{field}")

    # ------------------------------------------------------------ permissions

    def test_users_without_the_role_are_refused(self):
        frappe.set_user(PLAIN_USER)
        for method, payload in (
            (send_tally.sales, {"company": self.company, "date": today()}),
            (send_tally.customer_update, {"request_type": "Customer", "data": []}),
            (receive_tally.customer_group, {"data": []}),
            (receive_tally.voucher, {"data": []}),
        ):
            with self.assertRaises(frappe.PermissionError):
                call(method, payload)

    def test_role_alone_does_not_grant_reads(self):
        frappe.set_user(ROLE_ONLY_USER)
        with self.assertRaises(frappe.PermissionError):
            call(send_tally.journal, {"company": self.company})

    def test_only_sync_doctypes_can_be_marked(self):
        with self.assertRaises(frappe.PermissionError):
            call(send_tally.customer_update,
                 {"request_type": "User", "data": [{"docname": TALLY_USER}]})

    def test_missing_permission_is_explained(self):
        frappe.set_user(ROLE_ONLY_USER)
        result = send(receive_tally.uom, {"doctype": "UOM", "uom_name": "Tally Crate"})
        self.assertIn("permission", result[0]["message"].lower())

    def test_endpoints_refuse_other_doctypes(self):
        record = {"doctype": "User", "uom_name": "x", "email": "evil@example.com",
                  "tally_masterid": "1", "company": self.company}
        for method in (receive_tally.uom, receive_tally.voucher):
            self.assertIn("not accepted", send(method, record)[0]["message"])
        self.assertFalse(frappe.db.exists("User", "evil@example.com"))

    # ------------------------------------------------------------ masters

    def test_masters_are_insert_only(self):
        warehouse = {"doctype": "Warehouse", "warehouse_name": "Tally Godown", "company": self.company}
        self.assertEqual(send(receive_tally.warehouse, warehouse)[0]["message"], "Success")
        self.assertEqual(send(receive_tally.warehouse, warehouse)[0]["message"], "Already Exists")

        account = {"doctype": "Account", "account_name": "Tally Rent", "company": self.company,
                   "parent_account": self.account("Indirect Expenses")}
        self.assertEqual(send(receive_tally.account, account)[0]["message"], "Success")
        self.assertEqual(send(receive_tally.account, account)[0]["message"], "Already Exists")

    def test_bad_record_does_not_affect_the_rest(self):
        result = send(
            receive_tally.warehouse,
            {"doctype": "Warehouse", "warehouse_name": "Good One", "company": self.company},
            {"doctype": "Warehouse", "warehouse_name": "Bad One", "company": "No Such Company"},
            {"doctype": "Warehouse", "warehouse_name": "Good Two", "company": self.company},
        )
        self.assertEqual([r["message"] == "Success" for r in result], [True, False, True])
        self.assertTrue(frappe.db.exists("Warehouse", self.account("Good Two")))
        self.assertFalse(frappe.db.exists("Warehouse", {"warehouse_name": "Bad One"}))

    def test_item_with_hsn(self):
        item = {"doctype": "Item", "item_code": "TALLY-ITEM", "item_name": "Tally Item",
                "item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
                "stock_uom": "Nos", "gst_hsn_code": "100630"}
        self.assertEqual(send(receive_tally.item, item)[0]["message"], "Success")
        self.assertEqual(send(receive_tally.item, item)[0]["message"], "Already Exists")

    def group(self, name, parent="", revenue="No", debit="Yes"):
        return {"doctype": "Account", "company": self.company, "account_name": name,
                "tally_parent": parent, "is_revenue": revenue, "is_deemed_positive": debit}

    def test_ledgers_import_once_their_groups_exist(self):
        ledgers = [
            {"doctype": "Account", "company": self.company, "account_name": name,
             "parent_account": self.account(parent)}
            for name, parent in (
                ("ADVANCE TAX", "Test Loans & Advances (Asset)"),
                ("SAMPLE AGENT", "TEST SALES COMMISSION"),
                ("SAMPLE CONTRACTOR", "TEST EXPENSE CREDITORS"),
            )
        ]
        for result in send(receive_tally.account, *ledgers):
            self.assertIn("Could not find Parent Account", result["message"])

        # Children deliberately listed before their parents.
        results = send(
            receive_tally.account_group,
            self.group("TEST SALES COMMISSION", "Indirect Expenses", "Yes", "Yes"),
            self.group("TEST EXPENSE CREDITORS", "Sundry Creditors", "No", "No"),
            self.group("Sundry Creditors", "Current Liabilities", "No", "No"),
            self.group("Current Liabilities", "\x04 Primary", "No", "No"),
            self.group("Test Loans & Advances (Asset)", "Current Assets"),
            self.group("Current Assets", "\x04 Primary"),
            self.group("Indirect Expenses", "", "Yes", "Yes"),
        )
        self.assertEqual(
            [r["message"] for r in results if r["message"] not in ("Success", "Already Exists")], []
        )
        self.assertEqual([r["message"] for r in send(receive_tally.account, *ledgers)], ["Success"] * 3)

    def test_primary_group_goes_under_the_matching_root(self):
        for name, revenue, debit, root_type in (
            ("Tally Primary A", 0, 1, "Asset"), ("Tally Primary L", 0, 0, "Liability"),
            ("Tally Primary I", 1, 0, "Income"), ("Tally Primary E", 1, 1, "Expense"),
        ):
            result = send(receive_tally.account_group, self.group(name, "", revenue, debit))[0]
            self.assertEqual(result["message"], "Success")
            self.assertEqual(
                frappe.db.get_value("Account", self.account(name), "root_type"), root_type)

    def test_group_with_unknown_parent_is_reported(self):
        result = send(receive_tally.account_group, self.group("Orphan", "Nowhere"))[0]
        self.assertIn("Send it first", result["message"])

    # ------------------------------------------------------------ parties

    def test_supplier_contact_and_address_use_the_code(self):
        record = self.party(
            "Supplier", code="S001", name="Bharat Traders", ledgercontact="Ravi",
            ledgermobile="9822012345", address1="12 MG Road", city="Pune",
            state="Maharashtra", country="India", pincode="411001",
        )
        self.assertEqual(send(receive_tally.supplier, record)[0]["message"], "Success")

        for doctype in ("Contact", "Address"):
            self.assertTrue(frappe.db.exists(
                "Dynamic Link", {"parenttype": doctype, "link_name": "S001"}), doctype)
        self.assertTrue(frappe.db.exists(
            "Account", {"account_name": "Bharat Traders", "company": self.company}))

    def test_no_placeholder_contact_details(self):
        send(receive_tally.customer, self.party(ledgercontact="Meena"))
        contact = frappe.db.get_value(
            "Dynamic Link", {"parenttype": "Contact", "link_name": "C001"}, "parent")
        doc = frappe.get_doc("Contact", contact)
        self.assertEqual((len(doc.email_ids), len(doc.phone_nos)), (0, 0))

    def test_failed_address_is_reported_and_party_kept(self):
        result = send(receive_tally.customer, self.party(address1="Somewhere", country="Narnia"))
        self.assertTrue(result[0]["message"].startswith("Saved with errors - Address"))
        self.assertTrue(frappe.db.exists("Customer", "C001"))

    # ------------------------------------------------------------ opening bills

    def test_opening_bill_is_never_replaced(self):
        send(receive_tally.customer, self.party())
        first = self.opening(self.bill("C001"))[0]
        self.assertEqual(first["message"], "Success")

        again = self.opening(self.bill("C001"))[0]
        self.assertEqual(again["message"], "Already Exists")
        self.assertEqual(again["docname"], first["docname"])

        changed = self.opening(self.bill("C001", amount=900))[0]
        self.assertIn("Not changed", changed["message"])
        invoice = frappe.get_doc("Sales Invoice", first["docname"])
        self.assertEqual((invoice.docstatus, invoice.grand_total), (1, 500))

    def test_same_bill_reference_for_two_parties(self):
        send(receive_tally.customer, self.party(), self.party(code="C002", name="Kiran Mart"))
        one = self.opening(self.bill("C001", "BR-1"))[0]
        two = self.opening(self.bill("C002", "BR-1", 700))[0]
        self.assertEqual((one["message"], two["message"]), ("Success", "Success"))
        self.assertNotEqual(one["docname"], two["docname"])
        self.assertEqual(frappe.db.get_value("Sales Invoice", one["docname"], "docstatus"), 1)

    def test_opening_bill_for_a_missing_party_is_explained(self):
        result = self.opening(self.bill("NOBODY", "NP-1"))[0]
        self.assertIn("Send it first", result["message"])

    def test_failed_opening_bill_leaves_no_draft(self):
        send(receive_tally.customer, self.party())
        bad = self.bill("C001", "BAD-1")
        bad["debit_to"] = self.account("No Such Account")
        self.assertNotEqual(self.opening(bad)[0]["message"], "Success")
        self.assertFalse(frappe.db.exists("Sales Invoice", "BAD-1"))

    # ------------------------------------------------------------ vouchers

    def test_voucher_resend_returns_its_own_name(self):
        first, second = send(receive_tally.voucher, self.journal("1", "T-1"),
                             self.journal("2", "T-2"))
        self.assertEqual((first["docname"], second["docname"]), ("T-1", "T-2"))

        result = send(receive_tally.voucher, self.journal("2", "T-2"), self.journal("1", "T-1"))
        self.assertEqual([r["message"] for r in result], ["Already Exists"] * 2)
        self.assertEqual([r["docname"] for r in result], ["T-2", "T-1"])

    def test_repeated_voucher_number(self):
        send(receive_tally.voucher, self.journal("1", "T-9"))
        other = send(receive_tally.voucher, self.journal("2", "T-9"))[0]
        self.assertEqual((other["message"], other["docname"]), ("Success", "T-9-2"))

    def test_earlier_import_without_reference_is_not_duplicated(self):
        send(receive_tally.voucher, self.journal("1", "OLD-1"))
        frappe.db.set_value("Journal Entry", "OLD-1", "tally_ref", None)

        lost = send(receive_tally.voucher, self.journal("1", "OLD-1"))[0]
        self.assertIn("Possible duplicate", lost["message"])

        known = send(receive_tally.voucher, self.journal("1", "OLD-1", webstatus_docname="OLD-1"))[0]
        self.assertEqual((known["message"], known["docname"]), ("Already Exists", "OLD-1"))

    def test_submit_on_request_and_rollback_on_failure(self):
        ok = send(receive_tally.voucher, self.journal("5", "S-1", docstatus=1))[0]
        self.assertEqual(frappe.db.get_value("Journal Entry", ok["docname"], "docstatus"), 1)

        unbalanced = self.journal("6", "S-2", docstatus=1)
        unbalanced["accounts"][1]["credit_in_account_currency"] = 5
        self.assertNotEqual(send(receive_tally.voucher, unbalanced)[0]["message"], "Success")
        self.assertFalse(frappe.db.exists("Journal Entry", "S-2"))

    def test_client_cannot_set_protected_fields(self):
        record = self.journal("7", "P-1", owner="Administrator", is_synced="No",
                              flags={"ignore_permissions": True})
        send(receive_tally.voucher, record)
        doc = frappe.get_doc("Journal Entry", "P-1")
        self.assertEqual((doc.owner, doc.is_synced), (TALLY_USER, "Yes"))

    # ------------------------------------------------------------ outbound

    def test_documents_from_tally_are_not_sent_back(self):
        send(receive_tally.voucher, self.journal("8", "IN-1", docstatus=1))
        self.assertNotIn("IN-1", self.pending_journals())

        doc = frappe.get_doc("Journal Entry", "IN-1")
        doc.cancel()
        self.assertNotIn("IN-1", self.pending_journals())

    def test_erpnext_documents_are_queued_marked_and_requeued(self):
        doc = self.erp_journal()
        doc.submit()
        self.assertIn(doc.name, self.pending_journals())

        call(send_tally.customer_update,
             {"request_type": "Journal Entry", "data": [{"docname": doc.name}]})
        self.assertNotIn(doc.name, self.pending_journals())

        doc.reload()
        doc.cancel()
        self.assertIn(doc.name, self.pending_journals())

    def test_duplicate_of_a_tally_document_is_queued(self):
        send(receive_tally.voucher, self.journal("10", "DUP-1"))
        original = frappe.get_doc("Journal Entry", "DUP-1")

        # What "Duplicate" does: fields marked no_copy are dropped.
        duplicate = frappe.copy_doc(original, ignore_no_copy=False)
        self.assertFalse(duplicate.tally_ref)
        duplicate.posting_date = today()
        duplicate.insert()
        duplicate.submit()
        self.assertIn(duplicate.name, self.pending_journals())

    def test_every_outbound_endpoint_runs(self):
        payload = {"company": self.company, "date": today(), "branch": "Pune, Mumbai"}
        for method in (send_tally.customer, send_tally.supplier, send_tally.journal,
                       send_tally.purchase, send_tally.sales, send_tally.payments,
                       send_tally.stock_journals):
            self.assertIsInstance(call(method, payload), list, method.__name__)

    def test_erpnext_supplier_is_sent_with_contact_and_address(self):
        supplier = frappe.get_doc({
            "doctype": "Supplier", "supplier_name": "ERP Supplier", "company": self.company,
        }).insert()
        for doc in (
            {"doctype": "Contact", "first_name": "Neha",
             "email_ids": [{"email_id": "neha@example.com", "is_primary": 1}]},
            {"doctype": "Address", "address_title": "ERP Supplier", "address_type": "Billing",
             "address_line1": "1 Road", "city": "Pune", "state": "Maharashtra",
             "country": "India", "pincode": "411001"},
        ):
            doc["links"] = [{"link_doctype": "Supplier", "link_name": supplier.name}]
            frappe.get_doc(doc).insert()

        rows = call(send_tally.supplier, {"company": self.company})
        row = next(r for r in rows if r["name"] == supplier.name)
        self.assertEqual(row["email_id"], "neha@example.com")
        self.assertEqual(row["taddress"].city, "Pune")
