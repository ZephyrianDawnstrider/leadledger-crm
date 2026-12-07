---
type: work-record
project_id: leadledger-crm
date: 2026-12-07
owner: LeadLedger portfolio project
review_status: reconstructed-from-verified-release-evidence
---

# LeadLedger six-workspace release and walkthrough, December 5–7

## Goal and starting state
The earlier standalone sales demo did not show what sales management, leadership, administration, HR operations and accounts could do. The initial video also did not show enough continuous interaction. The owner wanted a fuller portfolio example using fictional data only, separate from any employer system.

## Owner decisions
Build six role workspaces and show one complete fictional deal handoff. Preserve the single-user demo. Publish the finished walkthrough and link it from the project README and GitHub profile. This was not approval to deploy the application or submit a job application.

## Work performed
- [Implementation e0265be](https://github.com/ZephyrianDawnstrider/leadledger-crm/commit/e0265be3e43624854dcebbd9e657588910c8e517): `app.py` added role-mode application startup and separate SQLite data; `rbac.py` implemented session checks, team/role boundaries, reporting, billing and staff lifecycle; the workspace frontend exposes those flows. `test_rbac.py` verifies behavior. `docs/legacy-demo.md` keeps the original startup and limits.
- The fictional deal moves from Sales to Proposal, to a manager for reassignment and Won, then to Accounts for an invoice and simulated payment. Leadership sees aggregate booked/forecast numbers; admin and HR remain separate. A won deal is not cash collected.
- The early slideshow/sales-only cuts were superseded. The delivered 63-second cut records the running demo with captions. The first release attempt stopped before publication. The retry created the [public demo pre-release](https://github.com/ZephyrianDawnstrider/leadledger-crm/releases/tag/v3.0.0-demo). [Repo README link](https://github.com/ZephyrianDawnstrider/leadledger-crm/commit/78f83ad12237a25641dada1bbe32b1fdf0983fc2) and [profile README link](https://github.com/ZephyrianDawnstrider/ZephyrianDawnstrider/commit/f519e60b214ea4f9f20aac45c6c5b01e74f7ae59) were documentation-only edits.

## Verification and effect
A fresh public clone passed 27 Python tests: 15 existing and 12 new. Browser checks exercised all six workspaces, a cross-team boundary, the invoice/payment path, admin changes and HR session revocation. A signed-out MP4 download matched SHA-256 `007513a683b6fad14b66d8abd7d24bf2cd5a785de55d43bd0f6cff4a2f000dcb`. Both README links were read back. These are demo checks, not production security or uptime evidence.

## State and recovery
Public: code, approved pre-release video and both links. Application remains loopback-only. The old demo starts separately with the documented legacy option and its own database; do not migrate either demo database as rollback. For an erroneous public video, revert the two README link commits and unpublish the asset only with authorization. Company material and job application activity are out of scope.
