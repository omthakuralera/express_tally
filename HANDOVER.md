# Developer handover: Tally Prime to ERPNext

This repository is a fixed copy of [laxmantandon/express_tally](https://github.com/laxmantandon/express_tally), with the Tally scripts from [laxmantandon/tally_migration_tdl](https://github.com/laxmantandon/tally_migration_tdl) added under `tdl/`.

| Folder | Runs on | Purpose |
|---|---|---|
| `express_tally/` | ERPNext server (Frappe app) | API endpoints |
| `tdl/` | Tally Prime PC | Sends masters, balances and vouchers |

Target: **ERPNext 15**. Below, `ABBR` stands for the ERPNext company abbreviation.

## Status

| Item | State |
|---|---|
| App on ERPNext 15.112, without India Compliance | 29 integration tests pass |
| App on ERPNext 16.32, with India Compliance | 29 integration tests pass |
| ERPNext 15 with India Compliance | **Not tested** |
| Any of the Tally scripts running in Tally | **Not tested** |
| Sales, purchase, payment, stock and credit note imports | **No tests** |
| `bench get-app` from this repository | **Not tried** |
| ERPNext to Tally | Endpoints exist, **no Tally script calls them** |

## The error that started this

Importing ledgers with the original code failed with `Could not find Parent Account: <group> - ABBR`.

- No script sent Tally's account groups. Added `tdl/send/00_SEND_AccountGroup.txt` and the `receive_tally.account_group` endpoint.
- The ledger script excluded only ledgers directly under Sundry Debtors or Creditors. `tdl/send/04_SEND_Account.txt` now excludes the whole subtree.
- The ledger script marks a record as sent even when it fails, and accounts, customers and suppliers share that flag. Failed ledgers must be reset before retrying.

## Install on staging first

Do not run this on live books until the reconciliation below is signed off. Back up ERPNext and the Tally company.

1. Check what an earlier `express_tally` installation already created on the site.
2. Install the app. If the old one is installed, replace `apps/express_tally` with this repository instead.

```bash
bench get-app https://github.com/omthakuralera/express_tally.git
```

```bash
bench --site [site name] install-app express_tally
```

```bash
bench --site [site name] migrate
```

```bash
bench restart
```

3. Create an API user with the **Tally Integration** role plus Accounts Manager, Sales Master Manager, Purchase Master Manager, Item Manager and Stock Manager. Generate its API key and secret.
4. Confirm that `Debtors - ABBR`, `Creditors - ABBR` and `Temporary Opening - ABBR` exist.
5. Copy `tdl/` to the Tally PC and load `ExpressTallyIntegration.txt`. The compiled `.tcp` from the original repository is deliberately left out because it does not contain these changes.
6. In Tally, enable ERPNext integration and enter the host (use HTTPS), API key, secret, company name and abbreviation.
7. In the Account exceptions, select the failed lines and press **Reset Status**.

## Import order

1. Account Group, Account
2. Customer Group, Customer, Supplier Group, Supplier
3. Units, Item Group, Item, Warehouse
4. Account Opening, Customer Opening, Supplier Opening
5. Vouchers, starting with one month

Set account types (Bank, Cash, Tax) in ERPNext before importing payments, because ledgers arrive without one.

## Reconcile before going live

Compare trial balance, party outstanding (bill by bill) and stock between Tally and ERPNext. Have the accounts team sign off.

## Open items

- Test the Tally scripts, especially `$$IsBelongsTo` and `$$IsSysName` in the new group sender.
- There is no exception view in Tally for account groups. Check Error Log in ERPNext.
- Confirm that a licensed Tally Prime installation is used for live data, not Educational mode.
- Existing masters are never updated. The integration only inserts.
- On MariaDB 12, stock ERPNext 15.112 cannot save customers (SQL error in `get_loyalty_programs`). Use a MariaDB version the ERPNext release supports.
- Licence: upstream `hooks.py` says MIT, its README says GPLv3 and the TDL repository has no licence file. Confirm the terms with the author before distributing.

See [README.md](README.md) for how syncing behaves.
