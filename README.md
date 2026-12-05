# LeadLedger CRM

A standalone portfolio sandbox for a small inbound sales workflow: normalize contacts, process a repeatable webhook, search and stage incoming leads, and track follow-ups with an audit trail. All organizations, people, email addresses and events are fabricated. No employer code, data, screenshots or proprietary implementation are included. This demo was independently created with AI assistance; it is not employer work or a claim of unassisted authorship.

![LeadLedger dashboard showing a 42-lead fictional pipeline, inbound feed, and audit history](docs/dashboard.png)

[View the stage board](docs/pipeline-board.png) · [View the completed follow-up and lead history](docs/lead-history.png)

## Run it

Python 3.11+; no package installation or external services.

```sh
python app.py --expanded-demo --db :memory: --port 8765
```

Open <http://127.0.0.1:8765>. Omit `--db :memory:` to retain local state in `leadledger.sqlite3` across restarts. The expanded mode loads 42 fictional leads and sample activity **only into a fresh database**. Omit `--expanded-demo` for the original six-lead fixture. Restart an in-memory run to reset the demo.

1. Browse the populated **List** and **Board** views. Search or filter by stage to narrow either view.
2. Select **Send demo feed**: a whitespace/case variant of an existing address is skipped and one new lead, Blueglass Ceramics, is created. Select **Replay delivery**: the same receipt is recognized and no lead or audit event is added.
3. Find Blueglass through **Search leads** and open its record. Edit the lead to **Qualified** and **Avery**. Its history lists both changes and the original import.
4. Add a follow-up such as **Send sample pricing**, then complete it. The task and its completion are stored in SQLite, and both actions appear in the lead's history.

## API and design

| Method and path | Behavior |
| --- | --- |
| `GET /api/dashboard` | Returns leads, allowed owners/stages and the latest 40 events. |
| `POST /api/webhook` | Accepts a `delivery_id` and 1–50 `leads` with `company`, `contact` and `email`. Returns 201 for a new delivery, 200 for a replay and 409 for the same ID with different normalized content. |
| `GET /api/leads/{id}` | Returns the lead record, its tasks and up to 60 lead-specific audit entries. |
| `POST /api/leads/{id}` | Sets both `owner` and `stage`, returns `changed`, and records only the fields that changed. |
| `POST /api/leads/{id}/tasks` | Creates a follow-up from a nonblank `title` and records it as a lead event. |
| `POST /api/leads/{id}/tasks/{task_id}/complete` | Takes `{}`. Marks an in-scope task complete, records once, and returns `changed: false` on repeats. |

```sh
curl http://127.0.0.1:8765/api/webhook -H 'Content-Type: application/json' -d '{
  "delivery_id":"EXAMPLE-01",
  "leads":[
    {"company":"Cedar Lantern","contact":"Taylor Grove","email":"taylor@cedarlantern.example"}
  ]
}'
```

Contacts are matched by trimmed, lowercased email protected by a unique database key. Deliberately, matching contacts are not overwritten by imports, and address dots and plus tags are not altered. Delivery identity and per-contact uniqueness solve different problems: one handles retries, the other handles repeated contacts across distinct deliveries. SQLite transactions bind the lead changes, receipt and audit events. Each task belongs to one lead; completion verifies both IDs and stores its timestamp and audit event together. The frontend renders imported values as text.

## Tests and limits

```sh
python -m unittest -v
```

The 15 automated tests cover the HTTP flow, normalization, retries, conflicts, atomic validation, concurrent deliveries, audit/no-op behavior, scoped follow-ups, and reopened database persistence. A separate Chromium smoke test exercised the workflow at 1280×720 and the drawer on a 390px mobile viewport. This is a single-process, loopback-only demo, not a deployable multi-tenant service. It has no user authentication or authorization, webhook signatures, append-only evidence store, retries to downstream systems, or backup and recovery policy. Never connect real customers or sensitive data.
