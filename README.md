# LeadLedger CRM

LeadLedger is a local CRM portfolio project with **six separate role workspaces**, persisted in SQLite. It follows a fictional deal from a rep’s pipeline to a manager’s handoff and through invoicing and payment status. All data and credentials are made up. This is not a production CRM or a copy of any company system.

[Watch the 63-second walkthrough](https://github.com/ZephyrianDawnstrider/leadledger-crm/releases/tag/v3.0.0-demo) · Follow a fictional deal from sales and manager handoff to invoicing, then see leadership, admin and HR workspaces.

![Manager team pipeline with scoped reporting](docs/workspace-manager.jpg)

[Business head view](docs/workspace-leadership.jpg) · [Accounts view](docs/workspace-accounts.jpg)

## Run the role-based workspace

Python 3.11+; no third-party packages.

```sh
python app.py --db :memory:
```

Open **http://127.0.0.1:8765/**. For a demo that survives restarting, use `python app.py`, which defaults to a local `leadledger-workspace.sqlite3`. Use `--port 8780` if the default port is busy. If you have a v2 SQLite file, reopen it with `--legacy-demo --db PATH`. The role workspace uses a separate database and deliberately refuses a legacy file rather than rewriting its ownership, tasks or delivery history. The app only binds to loopback. **Do not expose it through a tunnel, proxy, or hosted service:** it intentionally ships with public sample credentials.

| Sample login | Workspace | Scope |
| --- | --- | --- |
| `avery`, `casey` | Sales | North rep; own leads and follow-ups |
| `jordan`, `riley` | Sales | South rep; own leads and follow-ups |
| `morgan` | Sales manager | North team; team leads, stage changes, reassignment |
| `priya` | Sales manager | South team; team leads, stage changes, reassignment |
| `director` | Business head | Read-only team performance across both teams |
| `admin` | System admin | Team setup, role assignments, and administrative audit |
| `hr` | HR operations | Staff directory and account lifecycle; not payroll |
| `accounts` | Accounts | Closed-won handoffs, sample invoicing and payment status |

Password for all demo accounts: `demo-only-2026`. Pick a role on the login page to fill the corresponding sample credentials. Use separate browser profiles or sign out before signing in as a different role.

## Try a deal handoff

1. Sign in as **avery**. Open a lead and move it to **Proposal**.
2. Sign out, then sign in as **morgan**. Find the same lead in the North team queue, reassign it to **Casey** if desired, and move it to **Won**.
3. Sign in as **accounts**. Find the new billing handoff, create an invoice in USD, then record the demo payment. A won deal is not cash collected, and no real money is moved.
4. Sign in as **director** to see team rollups. Sign in as **priya** to see a manager restricted to a different team. Reports and CSVs use the signed-in account’s scope. Forecast is the weighted open value (New 10%, Qualified 35%, Proposal 70%). Booked value comes from Won deals, and collected payments are only in Finance. “Current won share” is Won divided by all current leads, not a historical conversion rate. Stale means seven days without recorded activity, not an overdue task. Targets, currency and values are fictional; raw CSV money fields explicitly use integer USD cents.

## Verify and explore

```sh
python -m unittest discover -v
```

The [separate single-user integration demo](docs/legacy-demo.md) still supports its original data-import and replay-dedup showcase:

```sh
python app.py --legacy-demo --expanded-demo --db :memory:
```

## Boundaries

The dashboard is not an ERP, accounting ledger, or HRIS. It does not process payments, store employee documents, run payroll, age invoices, or integrate with enterprise identity providers. The seeded credentials and loopback HTTP are for a local demonstration only. Before considering real deployment, replace demo credentials and add TLS and secure cookie deployment, an identity and recovery process, operational security, backups, and privacy and abuse reviews.
