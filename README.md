# LeadLedger CRM

A standalone portfolio sandbox for a small inbound sales workflow: normalize contacts, process a repeatable webhook, and record changes to a lead. All organizations, people, email addresses and events are fabricated. No employer code, data, screenshots or proprietary implementation are included. This demo was independently created with AI assistance; it is not employer work or a claim of unassisted authorship.

![LeadLedger dashboard showing a fictional pipeline and audit history](docs/dashboard.png)

## Run it

Python 3.11+; no package installation or external services.

```sh
python app.py --db :memory: --port 8765
```

Open <http://127.0.0.1:8765>. Omit `--db :memory:` to retain local state in `leadledger.sqlite3` across restarts. To reset a recording, restart the in-memory process; no cleanup of local files is required.

1. The starting queue contains six leads. Select **Send demo feed**: a whitespace/case variant of an existing address is skipped and one new lead, Blueglass Ceramics, is created.
2. Select **Replay delivery**: the same receipt is recognized and neither a lead nor an audit event is added.
3. Edit Blueglass Ceramics, set **Qualified** and **Avery**, and save. Two explicit change events appear alongside the import receipt. Use the stage filter to inspect queue changes.

## API and design

| Method and path | Behavior |
| --- | --- |
| `GET /api/dashboard` | Returns leads, allowed owners/stages and the latest 40 events. |
| `POST /api/webhook` | Accepts a `delivery_id` and 1–50 `leads` with `company`, `contact` and `email`. Returns 201 for a new delivery, 200 for a replay and 409 for the same ID with different normalized content. |
| `POST /api/leads/{id}` | Sets both `owner` and `stage`, returns `changed`, and records only the fields that changed. |

```sh
curl http://127.0.0.1:8765/api/webhook -H 'Content-Type: application/json' -d '{
  "delivery_id":"EXAMPLE-01",
  "leads":[
    {"company":"Cedar Lantern","contact":"Taylor Grove","email":"taylor@cedarlantern.example"}
  ]
}'
```

Contacts are matched by trimmed, lowercased email protected by a unique database key. Deliberately, matching contacts are not overwritten by imports, and address dots and plus tags are not altered. Delivery identity and per-contact uniqueness solve different problems: one handles retries, the other handles repeated contacts across distinct deliveries. SQLite transactions bind the lead changes, receipt and audit events. The frontend renders imported values as text.

## Tests and limits

```sh
python -m unittest -v
```

Tests cover the HTTP flow, normalization, retries, conflicts, rollback-before-write on bad input, simultaneous deliveries, audit/no-op behavior and persistent reopening. This is a single-process, loopback-only demo, not a deployable multi-tenant service. It has no user authentication or authorization, webhook signatures, append-only evidence store, retries to downstream systems, or backup and recovery policy. Never connect real customers or sensitive data.
