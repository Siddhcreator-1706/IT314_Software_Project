# ResQ: Use Cases (final)

Group 30. This document updates the use cases of SRS v1 §7 to match the system as built (v1.0). Requirement IDs refer to [01-requirements-srs-v2.md](01-requirements-srs-v2.md).

## 1. Actors

| Actor | Kind | Description |
|---|---|---|
| Citizen (Normal User) | Primary | Registered member of the public. Reports incidents, tracks them, donates. |
| Public visitor | Primary | Anyone without an account. Reads the public map, alerts, shelters and safety content. |
| Dispatcher (Disaster Management) | Primary | Operational staff. Has some of the PUBLISHER, MODERATOR, CLOSURE, DISPATCH and SUPERVISOR permissions. |
| Field Responder (Field Team) | Primary | Member of a response team (a `TEAM` resource). Sees only that team's dispatches. |
| Administrator (Application Management) | Primary | Manages accounts, permissions, audit and system status. Has no operational access. |
| Payment gateway | Secondary system | Sandbox mock or Razorpay test mode. Hosts checkout and sends signed webhooks. |
| Alert feeds | Secondary system | SACHET CAP feed (Gujarat), replay fixture, and optional Google News and Bluesky (with optional help-need tagging via `/analyze-needs`, `DM-FR-30`). |
| AI triage service | Secondary system | `drch-ai-triage` (`/triage`), optional image/text classifiers (`fusion-v2`, `DM-FR-29`), and `/analyze-needs`. Gives advisory scenario, priority, classification, and confidence. |
| Scheduler | Secondary system | Backend background timer (escalation every 60 s; an ingestion poller in development only), GitHub `ingest-cron` (every 15 minutes on staging; production uses manual DM poll, defect `D-22`), and `classification-sweep` (every 15 minutes on staging and production). |

## 2. Use-case diagram

![Use-case diagram](diagrams/png/use-case.png)

Source: [diagrams/use-case.puml](diagrams/use-case.puml)

## 3. Use-case index

| UC | Name | Primary actor | Requirements | Sprint |
|---|---|---|---|---|
| UC-01 | Register / sign in / manage account | Citizen | NU-FR-01, 02, 14, 17 | S1–S3 |
| UC-02 | Report incident (and SOS) | Citizen | NU-FR-03, 04, 05, 13 | S1, S3 |
| UC-03 | Track my reports | Citizen | NU-FR-06, 07 | S1–S2 |
| UC-04 | Answer information request | Citizen | NU-FR-11 | S2 |
| UC-05 | Request withdrawal | Citizen | NU-FR-12 | S2 |
| UC-06 | Donate to campaign | Public visitor / Citizen | NU-FR-09 | S2–S3 |
| UC-07 | View public map, alerts, shelters, safety | Public visitor | NU-FR-08, 16 | S1–S3 |
| UC-08 | Staff sign-in with TOTP MFA | Dispatcher, Field, Admin | DM-FR-01, AM-FR-01, FT-FR-01 | S0, S2 |
| UC-09 | Verify / reject / request information / notes | Dispatcher | DM-FR-02, 03, 06, 07, 25 | S0–S3 |
| UC-10 | Review AI triage & photo advice | Dispatcher | DM-FR-05, 28 | S1–S3 |
| UC-11 | Review duplicates | Dispatcher | DM-FR-04 | S0, S3 |
| UC-12 | Dispatch team | Dispatcher | DM-FR-08, 09, 10, 22 | S0–S2 |
| UC-13 | Decide team request | Dispatcher (DISPATCH) | DM-FR-23 | S2 |
| UC-14 | Promote / dismiss signal | Dispatcher (PUBLISHER or SUPERVISOR) | DM-FR-21, 30 | S2–Buffer 3 |
| UC-15 | Close / reopen incident | Dispatcher (CLOSURE) | DM-FR-15 | S0 |
| UC-16 | Publish updates and safety content | Dispatcher (PUBLISHER) | DM-FR-11, 17 | S2–S3 |
| UC-17 | Manage campaigns, aid, resources, shelters, agencies, exports | Dispatcher | DM-FR-12, 13, 14, 16, 19, 20, 24, 26 | S0–S3 |
| UC-18 | Moderate evidence | Dispatcher (MODERATOR) | DM-FR-18 | S3 |
| UC-19 | Acknowledge / reject dispatch | Field Responder | FT-FR-01, 02 | S2 |
| UC-20 | Report progress and complete dispatch | Field Responder | FT-FR-03, 05 | S2 |
| UC-21 | Invite staff and manage accounts | Administrator | AM-FR-02, 15, 16 | S1–S3 |
| UC-22 | Verify audit chain, view system status | Administrator | AM-FR-04, 05, 06, 07, 08, 10, 11 | S0–S3 |
| UC-23 | Ingest external alerts & signals | Scheduler / Dispatcher (`DISPATCH` or `SUPERVISOR`) | DM-FR-21, 27, 30 | S2–Buffer 3 |
| UC-24 | Escalate overdue dispatch | Scheduler | DM-FR-09 | S0 |
| UC-25 | Get team recommendations | Dispatcher | DM-FR-22 | S1–S2 |
| UC-26 | Request backup | Field Responder | FT-FR-04 | S2, Buffer 3 |
| UC-27 | View report classification | Dispatcher | DM-FR-29 | Buffer 3 |
| UC-28 | Share team position | Field Responder | FT-FR-06 | Buffer 3 |

*Note on operational/admin controls:* `AM-FR-03` (environment variables), `AM-FR-06..08`, `AM-FR-10`, and `AM-FR-11` (rate limits) are platform-wide configuration/controls rather than separate interactive use-case bubbles and are summarised under `UC-22` (with gaps in [08-requirements-not-implemented.md](08-requirements-not-implemented.md)).

## 4. Use-case specifications

The specifications below cover the main flows in full. Every use case that changes state writes an `audit_logs` entry; this is not repeated in each one.

### UC-01 Register / sign in / manage account

- **Actor:** Citizen. **Requirements:** NU-FR-01, NU-FR-02, NU-FR-14, NU-FR-17.
- **Main flow:**
  1. The citizen registers via `POST /api/v1/auth/register` (creating a `NORMAL_USER` account only) or signs in with email/password (`POST /auth/login`) or Google (`POST /auth/google`).
  2. From `/account`, the citizen views or updates permitted profile fields (`GET/PATCH /me/profile`), switches UI language between English, Hindi and Gujarati, changes password (`POST /me/password`, which revokes active sessions), or deletes their account (`POST /me/account/deletion`).
- **Exceptions:** invalid credentials → generic `401`; 5 failed logins → 15-minute lockout; duplicate email → `409`. Forgot/reset password uses an emailed token (`POST /auth/forgot-password`, `/auth/reset-password`).

### UC-02 Report incident (and SOS)

- **Actor:** Citizen. **Requirements:** NU-FR-03, NU-FR-04, NU-FR-05, NU-FR-13.
- **Preconditions:** the citizen is signed in (UC-01).
- **Main flow:**
  1. The citizen opens `/report` and picks one of three scenario cards (or triggers the one-tap SOS shortcut on `/citizen/dashboard`, which sends device GPS inside Gujarat).
  2. The citizen enters a description (10–2000 characters), urgency and people affected, plus optional details.
  3. The citizen sets the location by GPS, a map pin or an address. A hint shows nearby existing incidents.
  4. The client sends `POST /api/v1/incidents` with an `Idempotency-Key`.
  5. The system validates the scenario, checks that the point is inside Gujarat and resolves the district. It creates the incident with status `SUBMITTED` and reference `INC-YYYY-NNNNNN`.
  6. The citizen may then attach up to 5 photos.
  7. The citizen sees the incident on **My reports**.
- **Alternative and exception flows:**
  - 4a. Retrying with the same key returns the original incident; no duplicate is created.
  - 5a. Unsupported scenario: 422 `UNSUPPORTED_SCENARIO`, and the page points to 112 / 101 / 108.
  - 5b. Outside Gujarat: 422 `OUTSIDE_GUJARAT`.
  - 5c. Too many requests: 429.
  - 6a. Photo too large or not an image: 422; the report itself stays.
- **Postconditions:** an incident is `SUBMITTED`, visible to DM staff and not yet public.

### UC-03 Track my reports

- **Actor:** Citizen. **Requirements:** NU-FR-06, NU-FR-07.
- **Preconditions:** the citizen is signed in (UC-01).
- **Main flow:**
  1. The citizen opens `/my-reports` (`GET /me/incidents`) to view own reports, status history timeline, verified updates and closure reasons.
  2. In-app notifications (`GET /me/notifications`, `POST /me/notifications/{id}/read`) show state changes; confirmed donation receipts appear under `/my-donations` (`GET /me/donations`).
- **Exception:** requesting another user's report returns `404` so existence is not leaked.

### UC-04 Answer information request

- **Actor:** Citizen.
- **Precondition:** the incident is `NEEDS_INFORMATION`.
- **Main flow:**
  1. The citizen receives a notification.
  2. The citizen opens the report and replies with text, a corrected location (checked against Gujarat) and/or a photo.
  3. The reply is stored in the status history and the incident returns to `SUBMITTED`, so it re-enters the verification queue.
- **Exception:** a reply on a report that is no longer waiting for information gets 409.

### UC-05 Request withdrawal

- **Actor:** Citizen. **Requirements:** NU-FR-12.
- **Preconditions:** the citizen owns the incident and its status is `SUBMITTED`, `NEEDS_INFORMATION` or `VERIFIED`.
- **Main flow:**
  1. The citizen submits a withdrawal request with an optional reason (`POST /me/incidents/{id}/withdrawal-request`).
  2. The system records `WITHDRAWAL_REQUESTED` in `incident_status_history` and `audit_logs` and flags the report for staff review; status does not change until a dispatcher rejects or closes it.
- **Exceptions:** already dispatched/closed → `409 NOT_WITHDRAWABLE`; duplicate request → `409 ALREADY_REQUESTED`.

### UC-06 Donate to campaign

- **Actor:** Citizen (or guest). **Secondary actor:** payment gateway.
- **Precondition:** an `ACTIVE` campaign exists.
- **Main flow:**
  1. The donor chooses the campaign and amount and whether to donate anonymously.
  2. The system creates the donation as `PENDING` and creates a gateway order.
  3. The donor pays in the gateway's checkout.
  4. The browser returns the signature, and the server verifies it. Alternatively, a signed webhook arrives first.
  5. The donation becomes `CONFIRMED` with receipt `REC-YYYY-NNNNNN`.
  6. **My donations** shows the receipt.
- **Exceptions:**
  - The donor cancels → `FAILED` (ABANDONED).
  - The gateway reports a failure → `FAILED` (GATEWAY_DECLINED).
  - 30 minutes pass without payment → `FAILED` (EXPIRED).
  - A webhook replay is ignored.
  - Amount mismatch → rejected and audited.
  - A late verified capture still confirms the donation.
- **Postcondition:** no donation is ever shown as confirmed without verification.

![Donation state machine](diagrams/png/state-donation.png)

![Sprint 3 sequence: donation](diagrams/png/sprint3-sequence.png)

### UC-07 View public map, alerts, shelters, safety

- **Actor:** Public visitor (or signed-in Citizen). **Requirements:** NU-FR-08, NU-FR-16.
- **Main flow:**
  1. Without signing in, the visitor opens `/`, `/safety` or `/how-to`.
  2. The system serves verified non-simulated incidents (coordinates rounded to 4 decimals, no reporter PII via `GET /public/incidents`), active SACHET/fallback alerts (`/public/alerts`), open shelters (`/public/shelters`), published updates (`/public/updates`), active campaigns (`/public/campaigns`) and approved safety guides (`/public/safety-content`).
- **Exceptions:** map tiles unavailable → list view remains; backend cold start → retry banner.

### UC-08 Staff sign-in with TOTP MFA

- **Actors:** Dispatcher, Field Responder, Administrator.
- **Main flow:**
  1. The user enters email and password. The system checks the Argon2id hash.
  2. The system answers `mfa_required` with a short-lived MFA token.
  3. The user enters the 6-digit TOTP code. The system verifies it against the encrypted secret.
  4. The system issues the session (access token plus rotating refresh token) in an httpOnly cookie and redirects to the role's home: `/dm`, `/field` or `/admin`.
- **Exceptions:**
  - Wrong credentials → generic 401.
  - 5 failures → account locked for 15 minutes and all sessions revoked.
  - A signed-in user of another role who opens a workspace is redirected to their own area.

### UC-09 Verify / reject / request information

- **Actor:** Dispatcher.
- **Precondition:** the incident is `SUBMITTED` or `NEEDS_INFORMATION`.
- **Main flow:**
  1. The dispatcher opens the incident: evidence, timeline, map, duplicates and AI panel.
  2. The dispatcher chooses Verify (priority and rationale required), Reject (rationale) or Request information (question).
  3. The system locks the row, checks the `version` and applies the transition. It writes the history and notifies the reporter.
- **Extensions:** UC-10 (AI advice) and UC-11 (duplicates) can be used before deciding.
- **Exceptions:**
  - Someone else changed the incident → 409 `VERSION_CONFLICT`.
  - Invalid transition → 409 `INVALID_TRANSITION`.
- **Postcondition:** a `VERIFIED` incident appears on the public map.

### UC-10 Review AI triage & photo advice

- **Actor:** Dispatcher. **Secondary actor:** AI triage service. **Requirements:** DM-FR-05, DM-FR-28.
- **Main flow:**
  1. The dispatcher clicks *Run AI triage* (`POST /dm/incidents/{id}/ai-triage`).
  2. The backend removes PII from the text and calls `/triage`.
  3. The backend applies guardrails and stores the result in `ai_recommendations` (scenario, priority, confidence, factors).
  4. The dispatcher records Accept, Modify or Reject with a rationale (`POST /dm/incidents/{id}/ai-recommendations/{rec_id}/decision`).
  5. Optionally, the dispatcher triggers advisory photo analysis (`POST /dm/incidents/{id}/photo-analyse`, `DM-FR-28`).
- **Exceptions:** service down → `UNAVAILABLE` (or `503 AI_PHOTO_UNAVAILABLE` for photo analysis until `AI_IMAGE_SERVICE_URL` is configured); confidence under the threshold → `LOW_CONFIDENCE`; invalid output → `UNSAFE_OUTPUT`. Manual triage continues in every case.
- **Rule:** the result never changes the incident by itself.

### UC-11 Review duplicates

- **Actor:** Dispatcher. **Requirements:** DM-FR-04.
- **Main flow:**
  1. On `/dm/incidents/[id]`, the dispatcher opens the duplicates panel (`GET /dm/incidents/{id}/duplicates`).
  2. The backend returns candidate incidents ranked by the `rules+text` score (0–1) with a plain-language explanation.
  3. The dispatcher records Link, Merge or Dismiss with a rationale (`POST /dm/incidents/{id}/duplicates/{candidate_id}/decision`); originals are preserved and nothing is merged automatically.

### UC-27 View report classification

- **Actor:** Dispatcher. **Secondary actor:** AI triage service / classifiers. **Requirements:** DM-FR-29.
- **Main flow:**
  1. When `CLASSIFIER_MODE` is `shadow` or `live`, citizen report submission, photo upload and information replies automatically queue a fusion-v2 job (fusing image `0.45`, text `0.35` and citizen prior `0.20`); stale jobs are swept by `POST /internal/classification/sweep`.
  2. On `/dm/incidents/[id]`, the dispatcher views the read-only *Report classification* card (`GET /dm/incidents/{id}/classification`) showing the final label (`FLOOD`, `FIRE`, `CYCLONE` or `UNDETERMINED`), confidence level, review flags and version history.
- **Rule:** purely advisory; classification failures never block citizen submission and never modify the incident.

### UC-12 Dispatch team (includes UC-25 Get team recommendations)

- **Actor:** Dispatcher (DISPATCH permission).
- **Precondition:** the incident is `VERIFIED` or `DISPATCHED`.
- **Main flow:**
  1. The dispatcher opens the ranked team recommendations (distance, capabilities, reasons).
  2. The dispatcher picks a team and writes instructions.
  3. The system creates a `REQUESTED` dispatch and reserves the resource under a row lock.
  4. The incident becomes `DISPATCHED`.
  5. The field team is notified.
- **Exceptions:**
  - Incident not verified → 409 `INCIDENT_NOT_VERIFIED`.
  - Not enough quantity left → 409 `RESOURCE_CONFLICT`; resource in maintenance or unavailable → 409 `RESOURCE_UNAVAILABLE`. In both cases nothing is created.
  - Same idempotency key → the existing dispatch is returned.

![Sprint 2 sequence: recommend and dispatch](diagrams/png/sprint2-sequence.png)

### UC-13 Decide team request

- **Actor:** Dispatcher (`DISPATCH` permission). **Requirements:** DM-FR-23.
- **Precondition:** a field team has raised an `OPEN` backup request (`UC-26`).
- **Main flow:**
  1. The dispatcher opens `/dm/team-requests` (`GET /dm/team-requests`).
  2. The dispatcher chooses `APPROVE` (which pre-fills a dispatch draft without automatically dispatching) or `DECLINE` with a rationale (`POST /dm/team-requests/{id}/decision`).
  3. The filing field team is notified and can view the decision on `/field`.
- **Exception:** already decided → `409 TEAM_REQUEST_ALREADY_DECIDED`.

### UC-14 Promote / dismiss signal

- **Actor:** Dispatcher with the PUBLISHER or SUPERVISOR permission.
- **Precondition:** the signal is `PENDING`.
- **Main flow:**
  1. The dispatcher reviews the signal: source, language, text, simulated flag and related signals.
  2. **Promote:** the system creates a `SUBMITTED` incident attributed to the ingestion system user, and the signal becomes `PROMOTED`.
  3. **Dismiss:** the signal becomes `DISMISSED`.
- **Exceptions:**
  - No coordinates → 422 `NO_LOCATION`.
  - Already handled → 409 `SIGNAL_NOT_PENDING`.

### UC-15 Close / reopen incident

- **Actor:** Dispatcher with the CLOSURE permission.
- **Main flow:**
  1. The dispatcher enters the closure reason and an optional public summary.
  2. The system checks for open dependencies (active dispatches).
  3. The incident becomes `CLOSED`.
- **Exception:** open dependencies → 409 `OPEN_DEPENDENCIES` unless the dispatcher overrides with a rationale.
- **Reopen:** a reason is required. The incident returns to the status it was closed from (RESOLVED → VERIFIED, REJECTED → SUBMITTED).

### UC-16 Publish updates and safety content

- **Actor:** Dispatcher (`PUBLISHER` permission). **Requirements:** DM-FR-11, DM-FR-17.
- **Main flow:**
  1. For public updates (`/dm/updates`), the publisher drafts (`POST /dm/public-updates`), publishes (`/publish`) or archives (`/archive`) updates visible on `/`.
  2. For safety guidance (`/dm/content`), staff draft guidance per scenario (`POST /dm/safety-content`), and a `PUBLISHER` approves (`/approval`) and publishes (`/publish`) it (`Draft → Approved → Published → Superseded`).
- **Exception:** missing `PUBLISHER` permission → `403 PERMISSION_REQUIRED`.

### UC-17 Manage campaigns, aid, resources, shelters, agencies and exports

- **Actor:** Dispatcher (`SUPERVISOR` for agencies; `DISPATCH` for dispatch-linked actions). **Requirements:** DM-FR-12, 13, 14, 16, 19, 20, 24, 26.
- **Main flow:**
  1. Manage donation campaigns (`/dm/campaigns`), operational needs, verified aid and allocations (`/dm/aid`), and inventory resources (`/dm/resources`).
  2. Maintain shelters with `occupancy <= capacity` (`/dm/shelters`); open shelters appear on `/`.
  3. Supervisors maintain external agency contacts (`/dm/agencies`).
  4. Review analytics (`/dm/analytics`) and export filtered queues as CSV (`/dm/incidents/export`, `/dm/dispatches/export`, rate-limited 10/h).

### UC-18 Moderate evidence

- **Actor:** Dispatcher (`MODERATOR` permission). **Requirements:** DM-FR-18.
- **Main flow:**
  1. The moderator opens `/dm/moderation` (`GET /dm/moderation/queue`) to inspect pending photo uploads.
  2. The moderator sets `APPROVED`, `QUARANTINED` or `REMOVED` with a rationale (`POST /dm/moderation/{id}/decision`).
- **Rule:** quarantined or removed items are never served to public or non-moderator staff views.

### UC-19 / UC-20 / UC-26 / UC-28 Field responder operations

- **Actor:** Field Responder. **Requirements:** FT-FR-01 to FT-FR-06.
- **Precondition:** signed in with TOTP MFA (`UC-08`); a dispatch for the responder's team is active.
- **Main flow:**
  1. The responder sees only their own team's assignments on `/field` (`GET /field/assignments`, `FT-FR-01`).
  2. The responder acknowledges (`ACKNOWLEDGED`) or rejects with a reason (`REJECTED`) (`UC-19`, `FT-FR-02`).
  3. The responder reports `EN_ROUTE` (`DISPATCHED`), `ON_SCENE` or `DELAYED` (`UC-20`, `FT-FR-03`).
  4. **UC-26 Request backup:** optionally raises a capability backup request (`POST /field/dispatches/{id}/team-requests`, `FT-FR-04`) and views the dispatcher's decision (`GET /field/team-requests`).
  5. **UC-28 Share team position:** optionally enables live position sharing (`POST /field/location`, `FT-FR-06`), updating the team's marker on `/dm/live-map`.
  6. The responder completes the dispatch → `COMPLETED`, releasing all resource assignments (`UC-20`, `FT-FR-05`).
- **Exceptions:**
  - Rejection needs a reason → `REJECTED`.
  - Another team's dispatch → `404`.
  - Late or contradictory report → `409`, audited and not applied.
  - Duplicate open backup request for the same capability → `409 DUPLICATE_OPEN_REQUEST`.
  - Position outside Gujarat → `422 OUTSIDE_GUJARAT`; no active dispatch → `409 NO_ACTIVE_DISPATCH`.
  - No acknowledgement within the timeout → `UC-24` escalation.

### UC-21 Invite staff and manage accounts

- **Actor:** Administrator (also DM supervisors for their own staff).
- **Main flow:**
  1. The inviter enters a name, email and role; for field accounts, also the team.
  2. The invitee receives a single-use link, sets a password and enrols TOTP.
  3. The administrator can disable or enable accounts, sign a user out everywhere, reset credentials and set DM permissions.
- **Exceptions:**
  - Duplicate email → 409.
  - Expired invitation → it can be resent.
  - An administrator cannot raise their own privileges.

### UC-22 Verify audit chain, view system status

- **Actor:** Administrator (`APP_MGMT`). **Requirements:** AM-FR-04, AM-FR-05.
- **Main flow:**
  1. The administrator opens `/admin/audit` (`GET /admin/audit`) to search/filter audit records and runs `POST /admin/audit/verify` to recompute the SHA-256 hash chain over `audit_logs`.
  2. The administrator opens `/admin/system` (`GET /admin/system`) to inspect service health, database connectivity and configuration status.

### UC-23 Ingest external alerts & signals

- **Actor:** Scheduler, or a dispatcher (`DISPATCH` or `SUPERVISOR` permission) using "Poll now".
- **Main flow:** the run takes an advisory lock, then for each enabled adapter it fetches items, sanitises them, stores them and records an `ingest_runs` row.

![Ingestion activity](diagrams/png/activity-ingestion.png)

- **Exception:** another run is active → SKIPPED. A source fails → that run is FAILED and the other sources continue.

### UC-24 Escalate overdue dispatch

- **Actor:** Scheduler (every 60 s).
- **Main flow:** every dispatch still `REQUESTED` after `DISPATCH_ACK_TIMEOUT_MINUTES` (default 15) is escalated once. The system writes `DISPATCH_ESCALATED`, and the dispatch shows as overdue in the console.

## 5. Changes from the v1 use cases

| v1 (SRS §7) | Final |
|---|---|
| 7.1 Incident reporting | UC-02. Gujarat geofence and photos added |
| 7.2 AI-assisted triage | UC-10, unchanged in principle (advisory) |
| 7.3 Monetary donation | UC-06, with server-side endings |
| 7.4 Physical aid contribution | Citizen side **not built**. The DM side is in UC-17 |
| 7.5 Emergency dispatch | UC-12, UC-25, with the field team acting itself (UC-19, UC-20, UC-26, UC-28) instead of staff recording for it |
| 7.6 Registration, login, role assignment | UC-01, UC-08, UC-21 (invitations) |
| 7.7 Evidence and content moderation | UC-18 |
| 7.8 Incident closure | UC-15, plus reopen |
| 7.9 Safety content authoring and approval | UC-16 |
| 7.10 Abuse and rate-limit control | Built into every endpoint (rate limits); there is no separate admin use case |
| 7.11 Data export or deletion (Optional) | Deletion only, part of the citizen account page |
| — | New: UC-07, UC-13, UC-14, UC-19, UC-20, UC-22, UC-23, UC-24, UC-25, UC-26, UC-27, UC-28 |
