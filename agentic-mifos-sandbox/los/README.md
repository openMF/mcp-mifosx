# LOS: loan origination service

Keeps commercial opportunities (leads and applicants) from first contact until they are registered in Fineract or discarded. It has its own database and is linked to Fineract by external ID: only a qualified opportunity reaches Fineract.

Leads from channels arrive through the OpenFn intake workflow, which records each one here in a single call with its own token, as the actor `intake` (see Intake). Once a person has moved an opportunity to `qualifying`, the OpenFn eligibility workflow checks it against the Fineract loan product and the applicant's history there, and moves it on to `documents` or pauses it with a reason code, as the actor `eligibility`. In `documents`, the OpenFn identity workflow checks the applicant's CURP constancia, uploaded here, with a vision model, records the result on the document, and moves the opportunity on to `assessing` or pauses it, as the actor `identity`. See the sandbox README, section 3.3.

The LOS has no access to Fineract. Once an opportunity is `qualified`, the registration workflow (an officer asks) first claims it here, so it cannot change while the workflow writes to Fineract (see Registration's claim); then it creates the client in Fineract as `agent-registration`, attaches to it the CURP image the identity check found valid, and submits the loan application, which that user may not approve; then it records their ids here (`POST /opportunities/{id}/registration`), which ends the claim. The opportunity's `external_id` becomes the loan's external ID in Fineract, and the CURP the client's.

Run it with the sandbox (`docker compose up -d`); the API and its docs are at http://localhost:8090/docs.

## Stages

```
new · contacting · qualifying · documents · assessing · pre_approved · qualified ──registration──▶ registered
 └─ any of these ──(reason_code)──▶ paused ──resume to any of these
 └─ any of these, or paused ──(reason_code)──▶ discarded
```

- An opportunity moves between the stages from `new` to `qualified` in either direction; whether it should is for the eligibility rules to decide. Every move is recorded.
- A move may carry `compared`: the opportunity as the decision to move it read it (its stage, CURP, name, phone, amount, currency, term and productive use). The move is then refused (`409`, naming what changed) if any of it changed since, by an edit or another move, so a decision is never applied to data it did not see. The eligibility workflow's moves must carry it (`422` without).
- `paused` and `discarded` need a `reason_code` (a lowercase name such as `not_interested`, `no_response`, `duplicate`). Resuming clears the reason.
- `registered` comes only from `qualified`, through the registration endpoint, with both Fineract ids. `registered` and `discarded` are final: no more moves, edits or consents.
- While registration holds its claim, no move is allowed, by anyone (see Registration's claim).

## Intake

A lead is recorded, and set aside if it cannot be worked on, in one call (`POST /opportunities/intake`) and one transaction, so two leads for one person, or one lead sent twice, cannot pass each other:

- `already_received`: an opportunity has the lead's `external_id` (the channel sent it again). Nothing changes, and the answer is that opportunity
- `discarded`: no phone and no email. Recorded, then discarded with `no_contact`, kept for the numbers
- `possible_duplicate`: an open or paused opportunity (not registered or discarded) has the lead's CURP, or else its phone. Recorded, then paused with `possible_duplicate`, and `duplicate_of` names the newest such opportunity and what matched, for a person to decide
- `created`: none of these. The lead stays `new`; whether it is complete is the workflow's to say

Before it looks, the call takes a lock on each of the lead's external ID, CURP and phone (as stored: the CURP in capitals, the phone without spaces), so a second lead for the same person waits until the first is recorded, then sees it. The audit trail shows `created`, then the `stage` move, both by `intake`.

The `POST /opportunities` an officer uses checks for neither, as before.

## Registration's claim

The registration workflow writes the client, its document, the loan application and a note to Fineract before it records them here, and the LOS refuses that record if the opportunity has moved or its CURP, name, amount, currency or term changed meanwhile. So the workflow first claims the opportunity (`POST /opportunities/{id}/registration/claim`, the `registration` token only): until it records the registration, releases the claim, or the claim expires, the LOS refuses (`409`) every stage move, a discard included, and every edit of those five fields, naming when the claim ends:

```json
{"detail": "registration in Fineract is under way: the opportunity cannot change until 16:52:10 UTC, or until the registration finishes"}
```

- Only a `qualified` opportunity is claimed (`409` otherwise). The workflow claims first and reads the opportunity under its claim, so what it checks is what it writes
- One run writes to Fineract at a time. While another run's claim is live and running, a claim is refused (`409`) before the run writes anything, naming when that claim ends; the workflow answers `in_progress`. Of two registrations asked at once, one registers:
  ```json
  {"detail": "another registration of this opportunity is under way, until 16:52:10 UTC or until it finishes"}
  ```
- Each run has its own claim, and the opportunity is held while any is live, a kept one included (below). Recording the registration ends every claim
- A run that stops before recording (`needs_review`, `invalid`, `identity_not_checked`), or fails before a loan application can exist in Fineract, releases its own claim (`DELETE /opportunities/{id}/registration/claim/{claim_id}?reason_code=`), never another's
- Before a loan application can exist (the run finds an earlier run's, or is about to send its own), the run marks its claim pending (`POST /opportunities/{id}/registration/claim/{claim_id}/pending`): from then on the opportunity is held with no time limit, until a registration is recorded or an officer reconciles it (below), so a run that dies or times out once the loan application may be in Fineract never leaves it unprotected. Refused (`409`) unless the claim is live and its run still writes; the run then writes no loan application:
  ```json
  {"detail": "this registration's claim has ended, so it may not write to Fineract: ask for the registration again"}
  ```
  Conductor marks it just before the loan application. OpenFn marks it at the end of its first job, once every check passed, because its Fineract job cannot reach the LOS: there, a run that dies anywhere after the checks leaves the opportunity pending
- While a claim is pending, every stage move and every edit of the five fields is refused, whatever `registration_claimed_until` says:
  ```json
  {"detail": "a loan application may be in Fineract for this opportunity: ask for its registration again to record it, or reconcile the registration once Fineract is checked"}
  ```
  The pending run's turn to write still ends when its claim does, so a registration asked again then claims it, finds the loan application in Fineract by the opportunity's external ID and records it, which ends the hold
- An officer reconciles a pending registration once Fineract is checked (`POST /opportunities/{id}/registration/reconcile?reason_code=`, the `officer` token only): when there is no loan application for the opportunity there, or it was withdrawn there (`no_loan_in_fineract`, `loan_withdrawn`). It ends every claim of the opportunity, and it may change again. Refused (`409`) while a registration run still writes; with nothing pending it changes nothing. A loan application that is there and right is recorded by asking for the registration again, not reconciled. `GET /opportunities?registration_pending=true` lists the opportunities waiting for one or the other. The reconcile carries the opportunity's `registration_runs` (how many registration runs have claimed it) as the officer read it before checking Fineract, and is refused (`409`) if a run claimed it since: that run may have written a loan application the check did not see
- A run that fails once the loan application may exist (it was found, or its request was sent), including one whose record here fails, keeps its claim (`POST /opportunities/{id}/registration/claim/{claim_id}/keep?reason_code=`): the opportunity cannot be discarded with the loan pending in Fineract, but the claim no longer counts as running, so a registration asked again claims it, reuses the loan and records it. A run that died without keeping its claim holds it as running until it expires
- A run releases a pending claim only when it knows it wrote no loan application (OpenFn's Fineract job stopped with `needs_review` before the loan application)
- A claim lasts `LOS_REGISTRATION_CLAIM_SECONDS` (900 by default, longer than a registration run may take), so a run that died before marking it pending holds the opportunity no longer than that; a registration asked again and recorded ends it at once
- Opt-out, consents, uploads and edits of the phone, email or productive use stay allowed: none of them makes the LOS refuse the registration
- `registration_claimed_until` on the opportunity is when the latest live claim ends (a time past is a claim that expired), `registration_pending` whether one of its claims is pending, and `registration_runs` how many runs have claimed it. The events `registration_claimed` (with its end), `registration_pending`, `registration_kept` and `registration_released` (each with the reason code) and `registration_reconciled` (the officer, with the reason code) record each one

## Consent and opt-out

Consent is the client's act. Bureau, SAT and contact consent are recorded by `POST /opportunities/{id}/consents/{bureau|sat|contact}`, with the time the LOS receives it; they cannot be set by editing the opportunity, and only the officer token allows this endpoint, never an agent's or a job's.

`POST /opportunities/{id}/opt-out` stops contact in any stage, clears contact consent and blocks moving to `contacting`. New contact consent lifts it while the opportunity is open; once it is `registered` or `discarded`, consents are refused (409) and the opt-out stays.

## API

| Method and path | |
|---|---|
| `POST /opportunities` | Create (stage `new`); `external_id` defaults to `opp-<id>` |
| `POST /opportunities/intake` | A lead from a channel, recorded and set aside in one transaction: `{outcome, opportunity, duplicate_of}`, where `outcome` is `created`, `discarded`, `possible_duplicate` or `already_received` (see Intake) |
| `GET /opportunities?stage=&phone=&national_id=&external_id=&registration_pending=&limit=` | Search, newest first (at most 200); `registration_pending=true` lists the registrations to record again or reconcile |
| `GET /opportunities/{id}` | One opportunity |
| `PATCH /opportunities/{id}` | Edit the applicant and loan fields; `null` clears a field |
| `POST /opportunities/{id}/stage` | `{stage, reason_code, reason_note, compared}`; with `compared` (the opportunity as the decision read it), refused (`409`) if any of it changed since. Required for `eligibility` |
| `POST /opportunities/{id}/consents/{kind}` | Record a consent |
| `POST /opportunities/{id}/opt-out` | Stop contact |
| `POST /opportunities/{id}/registration/claim` | Claim a `qualified` opportunity before writing to Fineract: `{claim_id, claimed_until, opportunity}`; `409` while another run's claim is running (see Registration's claim) |
| `DELETE /opportunities/{id}/registration/claim/{claim_id}?reason_code=` | Release that claim, when the registration stopped, or failed before a loan application could exist |
| `POST /opportunities/{id}/registration/claim/{claim_id}/keep?reason_code=` | Keep that claim, when the registration failed once its loan application may exist: the opportunity stays held, and a registration asked again may claim it |
| `POST /opportunities/{id}/registration/claim/{claim_id}/pending` | Mark that claim pending, just before a loan application can exist: the opportunity is held until a registration is recorded or an officer reconciles it; `409` unless the claim is live and its run still writes |
| `POST /opportunities/{id}/registration/reconcile?reason_code=&registration_runs=` | Officers, once Fineract is checked: end a pending registration's hold (no loan application there, or it was withdrawn); `registration_runs` as read before the check; `409` while a run still writes, or if a run claimed it since |
| `POST /opportunities/{id}/registration` | `{fineract_client_id, fineract_loan_id, compared}`: with `compared` (the CURP, name, amount, currency and term the loan application was made from), refused (`409`) if any changed since; ends the claim |
| `POST /opportunities/{id}/documents/{kind}` | Upload a document: the image is the body (see Documents) |
| `GET /opportunities/{id}/documents` | Its documents, newest first, without the images |
| `GET /opportunities/{id}/documents/{document_id}/content` | A document's image |
| `POST /opportunities/{id}/assessments` | Record an assessment, with the move it calls for (see Assessments) |
| `GET /opportunities/{id}/assessments` | Its assessments, newest first |
| `POST /opportunities/{id}/documents/{document_id}/check` | `{result, reasons, extracted, compared}`: what its check found, recorded with the move it calls for |
| `GET /opportunities/{id}/events` | Audit trail |

Every call but `/health` needs a caller's token (see Access). Phone numbers are stored without spaces, dashes or brackets and national IDs in upper case, so searches match however they were typed. Amounts are returned as strings (`"15000.00"`). The audit trail names the fields that changed, never their values.

## Documents

Identity documents are kept with the opportunity. `POST /opportunities/{id}/documents/curp` takes the image itself as the body, with `Content-Type: image/png` or `image/jpeg` (`curl --data-binary @curp.png`; `/docs` offers a file picker):

- At most 5 MB (`413`), and a complete file of that type, whatever the header says: a PNG from its signature and `IHDR` to `IEND`, a JPEG from its start to its end marker (`415`). The LOS checks those bytes and never decodes an image; reading it is left to the vision model
- Only while the opportunity is open (`409` once registered or discarded)
- Every upload is kept, with its size, SHA-256 and who uploaded it; the newest is the one checked

A check records `result` (`valid`, `request_document` or `document_mismatch`), `reasons` (`{code, detail}`) and `extracted`, what the vision model read (strings of at most 200 characters, booleans or numbers), and in the same transaction makes the move the result calls for: `valid` moves the opportunity on to `assessing`, `document_mismatch` pauses it with the reasons as its note, and with `request_document` it stays in `documents`. `compared` is the opportunity's `national_id` and `full_name` as the check read them. The LOS refuses the check (`409`) once it no longer applies: the opportunity is no longer in `documents`, a newer document of the same kind was uploaded, or its CURP or name changed since. The same check again (the same result, reasons and values read, with the CURP and name still the ones it compared), once applied, changes nothing, so an interrupted run can be retried. Any other check of the same document is a new check: checked like the first, and if it still applies, it replaces it. The events `document_added` and `document_checked` name the document, its kind and size, and the result; never the image or what was read from it. Only kind `curp` exists so far.

## Assessments

An assessment records the bureau result, the rules' and the decision agent's outcome, and the final `recommendation`: `approve`, `refer`, `reject` or `consent_missing` (nothing was queried), with its `reasons` (`{code, detail}`). Each one is kept; the newest is the current one. Recording it also makes the move it calls for, in the same transaction: a `reject` pauses the opportunity, its first reason code as `reason_code` and every reason in the note; `approve` (a proposal a person confirms by moving it to `pre_approved`) and `refer` leave it in `assessing`.

The LOS refuses an assessment (`409`) once it no longer applies: the opportunity has left `assessing`, or its CURP, name, amount, currency or term (`compared`) changed since the assessment read them. It refuses one that queried the bureau while no bureau consent is recorded: consent is the client's act. It also refuses a `consent_missing` once the consent is recorded: one recorded while the run went on makes that answer stale. An assessment may carry its `id` (the workflow makes one per run): the same assessment sent again with it, as a retried step does, changes nothing, and that `id` with other content is refused (`409`). Any other assessment is a new one, kept and checked. `bureau` may be at most 2000 characters and `rules` and `agent` 4000 each, written out as compact JSON (a letter such as "é" counts once); the agent's `findings` at most 2000. The event `assessed` names the recommendation and the reason codes, never the bureau result or the agent's findings.

## Access

Each caller has its own token, `LOS_<CALLER>_TOKEN` in the sandbox's `.env` (made by `scripts/gen-secrets.sh`), sent as `Authorization: Bearer <token>`. The token decides who the caller is and what it may do ([auth.py](auth.py)):

| Caller | Token | May |
|---|---|---|
| `intake` | `LOS_INTAKE_TOKEN`, in the OpenFn credential `los` | Record leads (`POST /opportunities/intake`) only: it can read no other opportunity and move none |
| `eligibility` | `LOS_ELIGIBILITY_TOKEN`, in the OpenFn credential `los-eligibility` | Read one opportunity, and move it from `qualifying` to `documents` or `paused`, with what its decision read (`compared`) |
| `identity` | `LOS_IDENTITY_TOKEN`, in the OpenFn credential `los-identity` | Read an opportunity, list its documents and read their images, record a check, and move it from `documents` to `assessing` or `paused` |
| `registration` | `LOS_REGISTRATION_TOKEN`, in the OpenFn credential `los-registration` | Read an opportunity, list its documents and read their images, read its audit trail, claim a `qualified` one and keep, release or mark pending the claim, and register it |
| `assessment` | `LOS_ASSESSMENT_TOKEN`, in the OpenFn credential `los-assessment` | Read an opportunity and record its assessment, whose only move is from `assessing` to `paused` |
| `officer` | `LOS_OFFICER_TOKEN`, for people (curl, the **Authorize** button at `/docs`) | Everything but registration's claim, including uploading documents and reconciling a pending registration |

- No token, or one the LOS does not know: `401`. A token that does not allow the call: `403`, and nothing is changed.
- `/health`, `/docs` and `/openapi.json` need no token; they hold no opportunity data.
- The audit trail names the caller. `intake`, `eligibility`, `identity`, `assessment` and `registration` are named by their token: an `X-Actor` naming anyone else is refused. People share the officer token, so `X-Actor` names the person, recorded as `officer:<name>` (`officer` without the header).
- The LOS does not start if a token is missing, shorter than 32 characters, or the same for two callers.

A new caller (an agent, a job) gets its own entry in `auth.py` and its own token.

Besides its database, only the OpenFn worker shares a network with the LOS (`los-api`, for the intake, eligibility and identity jobs), and its port is published on 127.0.0.1 only.

## Tests

The API tests need a Postgres database whose name ends in `_test` (they empty it):

```bash
pip install -r requirements.txt -r requirements-dev.txt
LOS_DB_HOST=localhost LOS_DB_NAME=los_test LOS_DB_USER=los LOS_DB_PASSWORD=los pytest
```
