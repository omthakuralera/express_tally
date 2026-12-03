<div align="left">

<h1>Tally To ERPNext Data Migration Tool</h1>

This tool helps migration of data from Tally Prime (Masters and transactions) to ERPNext using frappe rest apis.
- Migrate Masters (Account, Customer, Suppliers, Contact and Address)
- Migrate Transactions (Purchase Invoice, Sales Invoice, Payment Entry, Journal Entry)

</div>

## Prerequisite
* TDL Files: the [tdl](tdl) folder of this repository (based on https://github.com/laxmantandon/tally_migration_tdl)
* Tally Prime
* ERPNext Active Site
* india_compliance app is required https://github.com/resilient-tech/india-compliance

## Installation

Once you've [set up a Frappe site](https://frappeframework.com/docs/v14/user/en/installation/), installing Express Tally Integration is simple:

1. Download the app using the Bench CLI.

    ```bash
    bench get-app --branch [branch name] https://github.com/laxmantandon/express_tally.git
    ```

2. Install the app on your site.

    ```bash
    bench --site [site name] install-app express_tally
    ```


## Steps to Configure
* Configure TDL Files in tally
  - load `tdl/ExpressTallyIntegration.txt` in Tally Prime, see [HANDOVER.md](HANDOVER.md)

* Generate Authentication Keys
  Create a user with the **Tally Integration** role (added by this app) plus the normal ERPNext roles for the records it will read or create (for example Accounts Manager, Sales Master Manager, Purchase Master Manager, Item Manager, Stock Manager), then generate an api key and secret
  ![image](https://github.com/laxmantandon/express_tally/assets/24727535/73558d52-d260-4a38-b0a1-8c2ef307a50b)

* Setting up Auth Keys in Tally Prime
  - From Gateway of Tally -> F1 -> Addon Features -> F6
  Set *Enable ERPNext Integration* to Yes and specify auth keys and other parameters
  
  ![image](https://github.com/laxmantandon/express_tally/assets/24727535/5039845f-6a04-49e2-b45c-4a55933630f7)

* Migrating Data from Tally to ERPNext
  - From Gateway of Tally go to Display -> ERPNext -> Migrate to ERPNext
  
  ![image](https://github.com/laxmantandon/express_tally/assets/24727535/d7029c93-1a44-450b-b2f1-ef3655eb28ce)

* Observe result in ERPNext

![image](https://github.com/laxmantandon/express_tally/assets/24727535/f1b46186-89d0-42fb-9136-1df767adbdb7)

## How syncing behaves

All endpoints accept `POST` only and require the **Tally Integration** or System Manager role, in addition to the user's normal ERPNext permissions.

**Tally to ERPNext**

- Send **Account Group** before **Account**, otherwise ledgers fail with `Could not find Parent Account`. Groups under Sundry Debtors and Sundry Creditors are sent as customer and supplier groups instead. This needs the matching change in the TDL scripts.
- A group that already exists in ERPNext under the same name is reused where it is. A Tally primary group is placed under the ERPNext root of the same nature.
- Insert only. Existing records, including opening invoices, are never changed, cancelled or deleted.
- Each record is saved completely or not at all, and failures are reported per record. A customer or supplier is kept if only its account, contact or address fails; the response message then starts with `Saved with errors`.
- Records are recognised by a hidden `tally_ref` field built from the company, doctype and Tally master id (or `tally_guid` if sent). If one ERPNext company receives data from several Tally company files whose master ids overlap, send `tally_guid`.
- If a bill reference or voucher number is already used, the new document gets a suffix (`BILL-PARTY`, `NUMBER-MASTERID`). The name used is returned as `docname`. Payment references that quote the unsuffixed number need checking.
- An opening bill that already exists with a different amount, or that was cancelled in ERPNext, is reported and left alone. Correct it in ERPNext.

**ERPNext to Tally**

- Returns up to 100 unsynced records, oldest first. The client must call `send_tally.customer_update` to mark them as synced, or it will receive the same records again.
- Submitted and cancelled documents are returned (`docstatus` 1 and 2).
- Documents that came from Tally, including their amendments, are never queued for export. Changes made to them in ERPNext must be entered in Tally by hand.
- Customers and suppliers are filtered by their `company` field, so those without one are not returned.
- The TDL scripts do not call these endpoints, so you need your own Tally-side client.

## Upgrading from an earlier version

1. Run `bench --site [site name] migrate`. This adds the role and any missing custom fields; existing fields are not touched.
2. Give the **Tally Integration** role to the API user, otherwise every call is refused.
3. Before enabling export, review records with an empty `is_synced`. They count as unsynced, including anything imported from Tally by the earlier version.

## Tests

Passing on ERPNext 15.112 (without India Compliance) and 16.32 (with India Compliance).

On MariaDB 12, stock ERPNext 15.112 fails to save customers with an SQL syntax error in `get_loyalty_programs`. This is an ERPNext incompatibility, not part of this app. Use a MariaDB version that your ERPNext release supports.

Run on a test site only, with ERPNext installed and a company set up:

```bash
bench --site [test site] run-tests --app express_tally
```

## Errors and Exception Handling 
* From Gateway of Tally goto -> ERPNext -> Migration -> Exception (select object type )
  - You can check for exceptions here and make necessary changes in data
  - Check Error Log List in ERPNext for errors
  - Alternatively you check tally event log for more info
    
![image](https://github.com/laxmantandon/express_tally/assets/24727535/726a60b0-7291-4a82-a453-af3eb1d8a2fc)


## Planned Features

- Sync Alternate (Multiple Units)
- Sync Price Lists

## Contributing

- [Issue Guidelines](https://github.com/frappe/erpnext/wiki/Issue-Guidelines)
- [Pull Request Requirements](https://github.com/frappe/erpnext/wiki/Contribution-Guidelines)

## License

[GNU General Public License (v3)]
