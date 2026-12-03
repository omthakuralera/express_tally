from . import __version__ as app_version
app_name = "express_tally"
app_title = "Express Tally Integration"
app_publisher = "Laxman Tandon"
app_description = "This application sync data between tally and erpnext using frappe rest api"
app_icon = "octicon octicon-file-directory"
app_color = "grey"
app_email = "laxmantandon@gmail.com"
app_license = "MIT"

required_apps = ["erpnext"]

# Create the "Tally Integration" role and the sync custom fields.
after_install = "express_tally.install.setup"
after_migrate = "express_tally.install.setup"

# Queue records for export to Tally whenever they change in ERPNext.
_queue_for_tally = "express_tally.send_tally.update_tally_flag"

doc_events = {
	doctype: {
		"on_update": _queue_for_tally,
		"on_cancel": _queue_for_tally,
		"on_update_after_submit": _queue_for_tally,
	}
	for doctype in (
		"Customer",
		"Supplier",
		"Sales Invoice",
		"Purchase Invoice",
		"Payment Entry",
		"Journal Entry",
		"Stock Entry",
	)
}
