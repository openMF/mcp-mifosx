# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
"""Postgres storage of opportunities, their documents and their audit trail.

Every change locks the opportunity's row, applies the rules in rules.py and
records an event in the same transaction. Events name the fields that
changed, never their values, so personal data lives in one place only.
"""

import datetime
import hashlib
import json
import os
import uuid
from contextlib import contextmanager

import pg8000.native
from pg8000.exceptions import DatabaseError

import rules

# Applicant and loan fields; the only ones PATCH may change.
EDITABLE = ("full_name", "phone", "email", "national_id", "requested_amount", "currency", "term_months", "productive_use")
# The fields a registration compares when it is recorded (register): while registration holds its
# claim, they may not change, nor the stage, or what it wrote to Fineract would be left there.
REGISTRATION_FIELDS = ("national_id", "full_name", "requested_amount", "currency", "term_months")

_stages = ", ".join(f"'{stage}'" for stage in rules.STAGES)
_kinds = ", ".join(f"'{kind}'" for kind in rules.DOCUMENT_KINDS)
_results = ", ".join(f"'{result}'" for result in rules.CHECK_RESULTS)
_recommendations = ", ".join(f"'{recommendation}'" for recommendation in rules.RECOMMENDATIONS)
SCHEMA = (
    f"""
    CREATE TABLE IF NOT EXISTS opportunities (
        id uuid PRIMARY KEY,
        external_id text NOT NULL UNIQUE,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        channel text NOT NULL,
        stage text NOT NULL DEFAULT 'new' CHECK (stage IN ({_stages})),
        full_name text,
        phone text,
        email text,
        national_id text,
        requested_amount numeric(14, 2) CHECK (requested_amount > 0),
        currency text CHECK (currency ~ '^[A-Z]{{3}}$'),
        term_months integer CHECK (term_months BETWEEN 1 AND 600),
        productive_use text,
        bureau_consent_at timestamptz,
        sat_consent_at timestamptz,
        contact_consent_at timestamptz,
        opted_out boolean NOT NULL DEFAULT false,
        reason_code text,
        reason_note text,
        fineract_client_id bigint,
        fineract_loan_id bigint,
        CHECK (requested_amount IS NULL OR currency IS NOT NULL),
        CHECK ((fineract_client_id IS NULL) = (fineract_loan_id IS NULL)),
        CHECK ((stage = 'registered') = (fineract_loan_id IS NOT NULL))
    )
    """,
    # The end of the latest live registration claim (claim_registration), kept with the opportunity
    # so every answer shows it; a time past is a claim that expired. Added to a table made before
    # it, so an existing sandbox gets it when the LOS starts.
    "ALTER TABLE opportunities ADD COLUMN IF NOT EXISTS registration_claimed_until timestamptz",
    "CREATE INDEX IF NOT EXISTS opportunities_phone ON opportunities (phone)",
    "CREATE INDEX IF NOT EXISTS opportunities_national_id ON opportunities (national_id)",
    "CREATE INDEX IF NOT EXISTS opportunities_stage ON opportunities (stage, created_at)",
    """
    CREATE TABLE IF NOT EXISTS opportunity_events (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        opportunity_id uuid NOT NULL REFERENCES opportunities (id),
        at timestamptz NOT NULL DEFAULT now(),
        actor text NOT NULL,
        action text NOT NULL,
        from_stage text,
        to_stage text,
        detail jsonb NOT NULL DEFAULT '{}'
    )
    """,
    "CREATE INDEX IF NOT EXISTS opportunity_events_opportunity ON opportunity_events (opportunity_id, id)",
    # Each upload is kept; the latest check of a document replaces the earlier one.
    f"""
    CREATE TABLE IF NOT EXISTS opportunity_documents (
        id uuid PRIMARY KEY,
        opportunity_id uuid NOT NULL REFERENCES opportunities (id),
        kind text NOT NULL CHECK (kind IN ({_kinds})),
        content_type text NOT NULL,
        size integer NOT NULL CHECK (size > 0),
        sha256 text NOT NULL,
        content bytea NOT NULL,
        uploaded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        uploaded_by text NOT NULL,
        checked_at timestamptz,
        check_result text CHECK (check_result IN ({_results})),
        check_reasons jsonb,
        extracted jsonb,
        CHECK ((checked_at IS NULL) = (check_result IS NULL))
    )
    """,
    "CREATE INDEX IF NOT EXISTS opportunity_documents_opportunity ON opportunity_documents (opportunity_id, uploaded_at)",
    # Each assessment is kept; the newest is the current one.
    f"""
    CREATE TABLE IF NOT EXISTS opportunity_assessments (
        id uuid PRIMARY KEY,
        opportunity_id uuid NOT NULL REFERENCES opportunities (id),
        at timestamptz NOT NULL DEFAULT clock_timestamp(),
        actor text NOT NULL,
        recommendation text NOT NULL CHECK (recommendation IN ({_recommendations})),
        reasons jsonb NOT NULL DEFAULT '[]',
        bureau jsonb,
        rules jsonb,
        agent jsonb
    )
    """,
    "CREATE INDEX IF NOT EXISTS opportunity_assessments_opportunity ON opportunity_assessments (opportunity_id, at)",
    # Registration's claims, one per run: the opportunity is held while any is live, and a run
    # releases only its own.
    """
    CREATE TABLE IF NOT EXISTS opportunity_registration_claims (
        id uuid PRIMARY KEY,
        opportunity_id uuid NOT NULL REFERENCES opportunities (id),
        claimed_until timestamptz NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS opportunity_registration_claims_opportunity ON opportunity_registration_claims (opportunity_id)",
    # Whether the claim's run still writes to Fineract: one run at a time does. A run that failed
    # once its loan application may exist keeps its claim (keep_registration), which still holds
    # the opportunity but lets a run asked again claim it. Added to a table made before it.
    "ALTER TABLE opportunity_registration_claims ADD COLUMN IF NOT EXISTS running boolean NOT NULL DEFAULT true",
    # Whether the claim's run may have written a loan application to Fineract (pend_registration),
    # marked just before it writes one. A pending claim holds the opportunity with no time limit,
    # until a registration is recorded or an officer reconciles it (reconcile_registration); its
    # run's turn to write still ends at claimed_until, so a run asked again can record the loan.
    "ALTER TABLE opportunity_registration_claims ADD COLUMN IF NOT EXISTS pending boolean NOT NULL DEFAULT false",
    # Whether any of the opportunity's claims is pending, kept with it so every answer shows it and
    # officers can search for it (its stage is still qualified).
    "ALTER TABLE opportunities ADD COLUMN IF NOT EXISTS registration_pending boolean NOT NULL DEFAULT false",
    # How many registration runs have claimed the opportunity. An officer's reconcile carries the
    # count as it was read before Fineract was checked, and is refused if a run claimed it since:
    # that run may have written a loan application the check did not see.
    "ALTER TABLE opportunities ADD COLUMN IF NOT EXISTS registration_runs integer NOT NULL DEFAULT 0",
)
# A document without its image, for listings and replies.
DOCUMENT_COLUMNS = ("id, opportunity_id, kind, content_type, size, sha256, uploaded_at, uploaded_by,"
                    " checked_at, check_result, check_reasons, extracted")


class NotFound(Exception):
    """No opportunity, or no document of it, with that id (HTTP 404)."""


ASSESSMENT_COLUMNS = "id, opportunity_id, at, actor, recommendation, reasons, bureau, rules, agent"


def connect() -> pg8000.native.Connection:
    return pg8000.native.Connection(
        host=os.getenv("LOS_DB_HOST", "los-db"),
        port=int(os.getenv("LOS_DB_PORT", "5432")),
        database=os.getenv("LOS_DB_NAME", "los"),
        user=os.getenv("LOS_DB_USER", "los"),
        password=os.environ["LOS_DB_PASSWORD"],
    )


def create_schema(con: pg8000.native.Connection) -> None:
    for statement in SCHEMA:
        con.run(statement)


def _rows(con: pg8000.native.Connection, sql: str, **params) -> list[dict]:
    result = con.run(sql, **params)
    names = [column["name"] for column in con.columns or []]
    return [dict(zip(names, row)) for row in result or []]


@contextmanager
def _transaction(con: pg8000.native.Connection):
    con.run("START TRANSACTION")
    try:
        yield
    except BaseException:
        con.run("ROLLBACK")
        raise
    con.run("COMMIT")


def _locked(con: pg8000.native.Connection, opportunity_id: uuid.UUID) -> dict:
    found = _rows(con, "SELECT * FROM opportunities WHERE id = :id FOR UPDATE", id=opportunity_id)
    if not found:
        raise NotFound(f"no opportunity {opportunity_id}")
    return found[0]


def _check_not_claimed(con, row: dict) -> None:
    """Refuses a change while a registration holds a claim: until it records the registration,
    every run releases its claim, or the claims expire (a run that died). A pending claim (a loan
    application may be in Fineract) does not expire: an officer reconciles it."""
    if row["registration_pending"]:
        raise rules.Conflict("a loan application may be in Fineract for this opportunity: ask for its registration "
                             "again to record it, or reconcile the registration once Fineract is checked")
    until = row["registration_claimed_until"]
    if until is not None and until > _now(con):
        raise rules.Conflict("registration in Fineract is under way: the opportunity cannot change until "
                             f"{until.astimezone(datetime.timezone.utc):%H:%M:%S} UTC, or until the registration finishes")


def _same_json(stored, sent) -> bool:
    """Equal as JSON: object key order does not matter, and true is not 1 (Python's == says it is)."""
    return json.dumps(stored, sort_keys=True) == json.dumps(sent, sort_keys=True)


def _event(con, opportunity_id, actor, action, detail=None, from_stage=None, to_stage=None) -> None:
    con.run(
        "INSERT INTO opportunity_events (opportunity_id, actor, action, from_stage, to_stage, detail)"
        " VALUES (:id, :actor, :action, :from_stage, :to_stage, CAST(:detail AS jsonb))",
        id=opportunity_id, actor=actor, action=action, from_stage=from_stage, to_stage=to_stage,
        detail=json.dumps(detail or {}),
    )


def _set(con, opportunity_id, values: dict) -> dict:
    # Column names come from this module, never from the request.
    assignments = ", ".join(f"{column} = :{column}" for column in values)
    return _rows(con, f"UPDATE opportunities SET {assignments}, updated_at = now() WHERE id = :id RETURNING *",
                 id=opportunity_id, **values)[0]


def _insert(con: pg8000.native.Connection, fields: dict, actor: str) -> dict:
    """create()'s insert and its event, in the caller's transaction."""
    opportunity_id = uuid.uuid4()
    values = {**fields, "external_id": fields.get("external_id") or f"opp-{opportunity_id}"}
    columns = ", ".join(["id", *values])
    placeholders = ", ".join([":id", *(f":{column}" for column in values)])
    try:
        row = _rows(con, f"INSERT INTO opportunities ({columns}) VALUES ({placeholders}) RETURNING *",
                    id=opportunity_id, **values)[0]
    except DatabaseError as e:
        if e.args and isinstance(e.args[0], dict) and e.args[0].get("C") == "23505":
            raise rules.Conflict(f"an opportunity with external_id {values['external_id']} already exists") from None
        raise
    _event(con, opportunity_id, actor, "created", {"fields": sorted(fields)}, to_stage=row["stage"])
    return row


def create(con: pg8000.native.Connection, fields: dict, actor: str) -> dict:
    """Creates an opportunity in stage `new`; `external_id` defaults to opp-<id>."""
    with _transaction(con):
        return _insert(con, fields, actor)


# What a lead is matched on, for intake's locks
INTAKE_KEYS = ("external_id", "national_id", "phone")


def _set_aside(con, row: dict, stage: str, reason_code: str, reason_note: str, actor: str) -> dict:
    """Moves a lead intake has just created out of new, with the event a stage move writes."""
    moved = _set(con, row["id"], {"stage": stage, "reason_code": reason_code, "reason_note": reason_note})
    _event(con, row["id"], actor, "stage", {"reason_code": reason_code}, from_stage=row["stage"], to_stage=stage)
    return moved


def intake(con: pg8000.native.Connection, fields: dict, actor: str) -> tuple[str, dict, dict | None]:
    """A lead from a channel, recorded and set aside in one transaction: (outcome, opportunity,
    duplicate_of). Outcomes: already_received (its external_id is known; nothing changes),
    discarded (no phone or email), possible_duplicate (paused: an open or paused opportunity
    has its CURP, or else its phone; duplicate_of names the newest), or created."""
    with _transaction(con):
        # Leads that share an external ID, a CURP or a phone wait for each other, so the
        # second sees the first; taken in one order, so two leads never deadlock. The CURP
        # and phone come normalised, so a lock is on the value as stored. A collision of
        # two keys' hashes only makes two unrelated leads wait.
        for key in sorted(f"{column}:{fields[column]}" for column in INTAKE_KEYS if fields.get(column)):
            con.run("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))", key=key)
        if fields.get("external_id"):
            same = _rows(con, "SELECT * FROM opportunities WHERE external_id = :external_id",
                         external_id=fields["external_id"])
            if same:
                return "already_received", same[0], None
        row = _insert(con, fields, actor)
        if not fields.get("phone") and not fields.get("email"):
            # Nobody can contact the lead: kept for the numbers, not worked on
            return "discarded", _set_aside(con, row, rules.DISCARDED, "no_contact", "No phone or email", actor), None
        for on in ("national_id", "phone"):
            if not fields.get(on):
                continue
            # Column names come from this module, never from the request.
            found = _rows(con, f"SELECT external_id FROM opportunities WHERE {on} = :value AND id <> :id"
                               " AND stage NOT IN (:registered, :discarded) ORDER BY created_at DESC, id LIMIT 1",
                          value=fields[on], id=row["id"], registered=rules.REGISTERED, discarded=rules.DISCARDED)
            if found:
                # The same person in an open or paused opportunity: a person decides
                match = {"external_id": found[0]["external_id"], "on": on}
                return "possible_duplicate", _set_aside(con, row, rules.PAUSED, "possible_duplicate",
                                                        f"Matches {match['external_id']} on {on}", actor), match
        return "created", row, None


def get(con: pg8000.native.Connection, opportunity_id: uuid.UUID) -> dict:
    found = _rows(con, "SELECT * FROM opportunities WHERE id = :id", id=opportunity_id)
    if not found:
        raise NotFound(f"no opportunity {opportunity_id}")
    return found[0]


def search(con: pg8000.native.Connection, filters: dict, limit: int) -> list[dict]:
    """Newest first; `filters` maps column names to exact values."""
    where = " AND ".join(f"{column} = :{column}" for column in filters)
    sql = "SELECT * FROM opportunities" + (f" WHERE {where}" if where else "") + " ORDER BY created_at DESC, id LIMIT :limit"
    return _rows(con, sql, limit=limit, **filters)


def update(con: pg8000.native.Connection, opportunity_id: uuid.UUID, changes: dict, actor: str) -> dict:
    """Changes applicant and loan fields; `None` clears a field."""
    with _transaction(con):
        row = _locked(con, opportunity_id)
        rules.check_open(row["stage"])
        changed = {column: value for column, value in changes.items() if row[column] != value}
        if not changed:
            return row
        if any(column in REGISTRATION_FIELDS for column in changed):
            _check_not_claimed(con, row)
        merged = {**row, **changed}
        if merged["requested_amount"] is not None and merged["currency"] is None:
            raise rules.Invalid("a requested_amount needs a currency")
        row = _set(con, opportunity_id, changed)
        _event(con, opportunity_id, actor, "updated", {"fields": sorted(changed)})
    return row


def change_stage(con, opportunity_id, target: str, reason_code: str | None, reason_note: str | None, actor: str,
                 may_move=None, compared: dict | None = None) -> dict:
    """`may_move(current, target)` raises to refuse a move the caller may not make. `compared`
    holds the opportunity as the caller read it to decide the move; the move is refused if any
    of it changed. It is checked first: a move another caller already made is a change."""
    with _transaction(con):
        current = _locked(con, opportunity_id)
        changed = sorted(field for field, value in (compared or {}).items() if current[field] != value)
        if changed:
            raise rules.Conflict(f"the opportunity's {' and '.join(changed)} changed since it was read")
        if may_move:
            may_move(current["stage"], target)
        _check_not_claimed(con, current)
        rules.check_stage_change(current["stage"], target, reason_code, reason_note, current["opted_out"])
        # Paused and discarded keep their reason; any other stage clears it.
        row = _set(con, opportunity_id, {"stage": target, "reason_code": reason_code, "reason_note": reason_note})
        detail = {"reason_code": reason_code} if reason_code else {}
        _event(con, opportunity_id, actor, "stage", detail, from_stage=current["stage"], to_stage=target)
    return row


def record_consent(con, opportunity_id, kind: str, actor: str) -> dict:
    """Sets <kind>_consent_at to now; a consent already recorded keeps its time.
    Contact consent also lifts an opt-out."""
    column = f"{kind}_consent_at"
    with _transaction(con):
        row = _locked(con, opportunity_id)
        rules.check_open(row["stage"])
        values = {} if row[column] else {column: _now(con)}
        if kind == "contact" and row["opted_out"]:
            values["opted_out"] = False
        if not values:
            return row
        row = _set(con, opportunity_id, values)
        _event(con, opportunity_id, actor, "consent", {"consent": kind})
    return row


def opt_out(con, opportunity_id, actor: str) -> dict:
    """Stops contact in any stage, including registered and discarded."""
    with _transaction(con):
        row = _locked(con, opportunity_id)
        if row["opted_out"]:
            return row
        row = _set(con, opportunity_id, {"opted_out": True, "contact_consent_at": None})
        _event(con, opportunity_id, actor, "opt_out")
    return row


def register(con, opportunity_id, client_id: int, loan_id: int, actor: str, compared: dict | None = None) -> dict:
    """Records the Fineract client and loan application of a qualified opportunity.
    Repeating it with the same ids changes nothing. `compared` holds the fields the
    loan application was made from; the registration is refused if any changed."""
    with _transaction(con):
        row = _locked(con, opportunity_id)
        if row["stage"] == rules.REGISTERED:
            if (row["fineract_client_id"], row["fineract_loan_id"]) == (client_id, loan_id):
                return row
            raise rules.Conflict("the opportunity is already registered with other Fineract ids")
        rules.check_registration(row["stage"])
        changed = sorted(field for field, value in (compared or {}).items() if row[field] != value)
        if changed:
            raise rules.Conflict(f"the opportunity's {' and '.join(changed)} changed since the registration read them")
        con.run("DELETE FROM opportunity_registration_claims WHERE opportunity_id = :id", id=opportunity_id)
        row = _set(con, opportunity_id, {"stage": rules.REGISTERED, "fineract_client_id": client_id, "fineract_loan_id": loan_id,
                                         "registration_claimed_until": None, "registration_pending": False})
        _event(con, opportunity_id, actor, "registered", {"fineract_client_id": client_id, "fineract_loan_id": loan_id},
               from_stage="qualified", to_stage=rules.REGISTERED)
    return row


def _latest_claim(con, opportunity_id):
    """The end of the latest live claim on the opportunity, or None."""
    return con.run("SELECT max(claimed_until) FROM opportunity_registration_claims"
                   " WHERE opportunity_id = :id AND claimed_until > now()", id=opportunity_id)[0][0]


def _claims(con, opportunity_id) -> dict:
    """The opportunity's columns that sum up its claims, from the claims as they are now."""
    pending = con.run("SELECT EXISTS (SELECT 1 FROM opportunity_registration_claims WHERE opportunity_id = :id AND pending)",
                      id=opportunity_id)[0][0]
    return {"registration_claimed_until": _latest_claim(con, opportunity_id), "registration_pending": pending}


def claim_registration(con, opportunity_id, seconds: int, actor: str) -> tuple[uuid.UUID, dict]:
    """Claims a qualified opportunity for one registration run, before it writes to Fineract: while
    any run's claim is live, the stage and the fields registration compares may not change. One run
    writes at a time: while another run's claim is live and running, the claim is refused (409), so
    two runs never write the same client, document, loan application and note. A kept claim (a run
    that failed once its loan application may exist) does not refuse it. Each run has its own claim,
    ended by recording the registration (every claim), by the run releasing it, or after `seconds`
    (a run that died), unless it is pending (pend_registration): then an officer reconciles it.
    Returns the claim's id and the opportunity."""
    claim_id = uuid.uuid4()
    with _transaction(con):
        row = _locked(con, opportunity_id)
        rules.check_open(row["stage"])
        rules.check_registration(row["stage"])
        # From the clock once the row is locked, not the transaction's start (now()): a wait for the
        # lock must not shorten the claim, nor count a claim that ended during the wait as live
        clock = con.run("SELECT clock_timestamp()")[0][0]
        running = con.run("SELECT max(claimed_until) FROM opportunity_registration_claims"
                          " WHERE opportunity_id = :id AND running AND claimed_until > :clock",
                          id=opportunity_id, clock=clock)[0][0]
        if running is not None:
            raise rules.Conflict("another registration of this opportunity is under way, until "
                                 f"{running.astimezone(datetime.timezone.utc):%H:%M:%S} UTC or until it finishes")
        until = clock + datetime.timedelta(seconds=seconds)
        con.run("INSERT INTO opportunity_registration_claims (id, opportunity_id, claimed_until) VALUES (:id, :opportunity_id, :until)",
                id=claim_id, opportunity_id=opportunity_id, until=until)
        row = _set(con, opportunity_id, {"registration_claimed_until": _latest_claim(con, opportunity_id),
                                         "registration_runs": row["registration_runs"] + 1})
        _event(con, opportunity_id, actor, "registration_claimed", {"until": until.isoformat()})
    return claim_id, row


def release_registration(con, opportunity_id, claim_id: uuid.UUID, reason_code: str | None, actor: str) -> dict:
    """Releases one run's claim, when it stopped before recording a registration. Another run's
    claim still holds the opportunity: a run that lost a race releases only its own. A run releases
    its pending claim only when it knows it wrote no loan application."""
    with _transaction(con):
        row = _locked(con, opportunity_id)
        released = con.run("DELETE FROM opportunity_registration_claims WHERE id = :id AND opportunity_id = :opportunity_id"
                           " RETURNING id", id=claim_id, opportunity_id=opportunity_id)
        if not released:
            return row
        row = _set(con, opportunity_id, _claims(con, opportunity_id))
        _event(con, opportunity_id, actor, "registration_released", {"reason_code": reason_code} if reason_code else {})
    return row


def keep_registration(con, opportunity_id, claim_id: uuid.UUID, reason_code: str | None, actor: str) -> dict:
    """Keeps one run's claim when it failed once its loan application may exist in Fineract: the claim
    still holds the opportunity until it expires (a pending one, until an officer reconciles it) or a
    registration is recorded, but its run no longer
    writes, so a run asked again may claim it, reuse the loan and record it. An unknown, released,
    expired or already kept claim changes nothing."""
    with _transaction(con):
        row = _locked(con, opportunity_id)
        # From the clock once the row is locked, not the transaction's start (now()): a claim that
        # expired during the wait for the lock is not kept
        kept = con.run("UPDATE opportunity_registration_claims SET running = false WHERE id = :id"
                       " AND opportunity_id = :opportunity_id AND running AND claimed_until > clock_timestamp() RETURNING id",
                       id=claim_id, opportunity_id=opportunity_id)
        if not kept:
            return row
        _event(con, opportunity_id, actor, "registration_kept", {"reason_code": reason_code} if reason_code else {})
    return row


def pend_registration(con, opportunity_id, claim_id: uuid.UUID, actor: str) -> dict:
    """Marks one run's claim pending, just before the run writes a loan application to Fineract: the
    opportunity is then held with no time limit, until a registration is recorded or an officer
    reconciles it, so a run that dies or times out once the loan application may exist never leaves
    it unprotected. Refused (409) unless the claim is live and its run still writes, so a run whose
    claim ended never writes. A claim already pending changes nothing."""
    with _transaction(con):
        row = _locked(con, opportunity_id)
        # From the clock once the row is locked, not the transaction's start (now()), as keep_registration
        found = con.run("SELECT pending, running AND claimed_until > clock_timestamp() FROM opportunity_registration_claims"
                        " WHERE id = :id AND opportunity_id = :opportunity_id", id=claim_id, opportunity_id=opportunity_id)
        if not found or not found[0][1]:
            raise rules.Conflict("this registration's claim has ended, so it may not write to Fineract: "
                                 "ask for the registration again")
        if found[0][0]:
            return row
        con.run("UPDATE opportunity_registration_claims SET pending = true WHERE id = :id", id=claim_id)
        row = _set(con, opportunity_id, {"registration_pending": True})
        _event(con, opportunity_id, actor, "registration_pending")
    return row


def reconcile_registration(con, opportunity_id, reason_code: str, registration_runs: int, actor: str) -> dict:
    """Ends the hold of pending claims, once an officer has checked Fineract: there is no loan
    application for the opportunity, or it was withdrawn there (`reason_code`). Every claim of the
    opportunity ends. `registration_runs` is the opportunity's count as the officer read it before
    checking Fineract: refused (409) if a run claimed it since, as that run may have written a loan
    application the check did not see. Refused (409) while a registration run still writes, so the
    hold is never taken from under it. With nothing pending, nothing changes."""
    with _transaction(con):
        row = _locked(con, opportunity_id)
        clock = con.run("SELECT clock_timestamp()")[0][0]
        running = con.run("SELECT max(claimed_until) FROM opportunity_registration_claims"
                          " WHERE opportunity_id = :id AND running AND claimed_until > :clock",
                          id=opportunity_id, clock=clock)[0][0]
        if running is not None:
            raise rules.Conflict("a registration of this opportunity is under way, until "
                                 f"{running.astimezone(datetime.timezone.utc):%H:%M:%S} UTC or until it finishes: "
                                 "reconcile it once it ends")
        if row["registration_runs"] != registration_runs:
            raise rules.Conflict(f"a registration of this opportunity ran since it was read (registration_runs is "
                                 f"{row['registration_runs']}, not {registration_runs}): check Fineract again, then reconcile "
                                 f"with registration_runs={row['registration_runs']}")
        if not row["registration_pending"]:
            return row
        con.run("DELETE FROM opportunity_registration_claims WHERE opportunity_id = :id", id=opportunity_id)
        row = _set(con, opportunity_id, _claims(con, opportunity_id))
        _event(con, opportunity_id, actor, "registration_reconciled", {"reason_code": reason_code})
    return row


def add_document(con, opportunity_id, kind: str, content_type: str, content: bytes, actor: str) -> dict:
    """Keeps a document of an open opportunity; the event names its kind and size only."""
    document_id = uuid.uuid4()
    with _transaction(con):
        row = _locked(con, opportunity_id)
        rules.check_open(row["stage"])
        document = _rows(
            con,
            "INSERT INTO opportunity_documents (id, opportunity_id, kind, content_type, size, sha256, content, uploaded_by)"
            f" VALUES (:id, :opportunity_id, :kind, :content_type, :size, :sha256, :content, :actor) RETURNING {DOCUMENT_COLUMNS}",
            id=document_id, opportunity_id=opportunity_id, kind=kind, content_type=content_type, size=len(content),
            sha256=hashlib.sha256(content).hexdigest(), content=content, actor=actor,
        )[0]
        _event(con, opportunity_id, actor, "document_added", {"document_id": str(document_id), "kind": kind, "size": len(content)})
    return document


def documents(con: pg8000.native.Connection, opportunity_id: uuid.UUID) -> list[dict]:
    """The opportunity's documents without their images, newest first."""
    get(con, opportunity_id)
    return _rows(con, f"SELECT {DOCUMENT_COLUMNS} FROM opportunity_documents WHERE opportunity_id = :id"
                      " ORDER BY uploaded_at DESC, id", id=opportunity_id)


def document_content(con, opportunity_id: uuid.UUID, document_id: uuid.UUID) -> dict:
    """A document's content type and image."""
    found = _rows(con, "SELECT content_type, content FROM opportunity_documents WHERE id = :id AND opportunity_id = :opportunity_id",
                  id=document_id, opportunity_id=opportunity_id)
    if not found:
        raise NotFound(f"no document {document_id} of opportunity {opportunity_id}")
    return found[0]


def record_check(con, opportunity_id, document_id, result: str, reasons: list, extracted: dict, compared: dict, actor: str,
                 may_move=None) -> tuple[dict, dict]:
    """Records a document's check and the move its result calls for (rules.CHECK_MOVES) in one
    transaction, only while the check still applies: the opportunity in documents, the document
    the newest of its kind, and the applicant's fields in `compared` (CURP, name) the ones the
    check compared with it. The same check again (the same result, reasons and values read,
    with the CURP and name still the ones it compared), once applied, changes nothing, so an
    interrupted run can be retried; any other check is checked as a new one. Returns the
    document and the opportunity."""
    target = rules.CHECK_MOVES.get(result)
    with _transaction(con):
        row = _locked(con, opportunity_id)
        found = _rows(con, f"SELECT {DOCUMENT_COLUMNS} FROM opportunity_documents WHERE id = :id AND opportunity_id = :opportunity_id",
                      id=document_id, opportunity_id=opportunity_id)
        if not found:
            raise NotFound(f"no document {document_id} of opportunity {opportunity_id}")
        document = found[0]
        retry = (document["check_result"] == result
                 and _same_json(document["check_reasons"], reasons) and _same_json(document["extracted"], extracted)
                 and row["stage"] == (target or "documents")
                 and all(row[field] == value for field, value in compared.items()))
        if retry:
            return document, row
        rules.check_open(row["stage"])
        if row["stage"] != "documents":
            raise rules.Conflict(f"the opportunity is {row['stage']}, not documents: the check no longer applies")
        newest = _rows(con, "SELECT id FROM opportunity_documents WHERE opportunity_id = :opportunity_id AND kind = :kind"
                            " ORDER BY uploaded_at DESC, id LIMIT 1", opportunity_id=opportunity_id, kind=document["kind"])[0]
        if newest["id"] != document["id"]:
            raise rules.Conflict("a newer document of this kind was uploaded after this one: check that one")
        changed = sorted(field for field, value in compared.items() if row[field] != value)
        if changed:
            raise rules.Conflict(f"the opportunity's {' and '.join(changed)} changed since the check compared them")
        if target and may_move:
            may_move(row["stage"], target)
        document = _rows(
            con,
            "UPDATE opportunity_documents SET checked_at = now(), check_result = :result,"
            " check_reasons = CAST(:reasons AS jsonb), extracted = CAST(:extracted AS jsonb)"
            f" WHERE id = :id RETURNING {DOCUMENT_COLUMNS}",
            id=document_id, result=result, reasons=json.dumps(reasons), extracted=json.dumps(extracted),
        )[0]
        _event(con, opportunity_id, actor, "document_checked", {"document_id": str(document_id), "result": result})
        if target:
            # A paused opportunity keeps why: the reasons the check gave.
            reason_code, reason_note = (result, "; ".join(r["detail"] for r in reasons)[:1000] or None) if target == rules.PAUSED else (None, None)
            rules.check_stage_change(row["stage"], target, reason_code, reason_note, row["opted_out"])
            row = _set(con, opportunity_id, {"stage": target, "reason_code": reason_code, "reason_note": reason_note})
            _event(con, opportunity_id, actor, "stage", {"reason_code": reason_code} if reason_code else {},
                   from_stage="documents", to_stage=target)
    return document, row


def record_assessment(con, opportunity_id, recommendation: str, reasons: list, bureau: dict | None, rule_outcome: dict | None,
                      agent: dict | None, compared: dict, actor: str, may_move=None,
                      assessment_id: uuid.UUID | None = None) -> tuple[dict, dict]:
    """Records an assessment and the move its recommendation calls for (rules.ASSESSMENT_MOVES) in one
    transaction, only while it still applies: the opportunity in assessing, its fields in `compared` the ones
    the assessment used, and the client's bureau consent recorded for one that queried the bureau, not
    recorded for consent_missing (a consent recorded while the run went on makes it stale). An
    `assessment_id` already recorded is a retry: with the same content it changes nothing, with other content it
    is refused. The event names the recommendation and reason codes only."""
    target = rules.ASSESSMENT_MOVES.get(recommendation)
    with _transaction(con):
        row = _locked(con, opportunity_id)
        if assessment_id:
            found = _rows(con, f"SELECT {ASSESSMENT_COLUMNS} FROM opportunity_assessments WHERE id = :id", id=assessment_id)
            if found:
                same = ((found[0]["opportunity_id"], found[0]["recommendation"]) == (opportunity_id, recommendation)
                        and _same_json((found[0]["reasons"], found[0]["bureau"], found[0]["rules"], found[0]["agent"]),
                                       (reasons, bureau, rule_outcome, agent)))
                if not same:
                    raise rules.Conflict(f"assessment {assessment_id} is already recorded with other content")
                return found[0], row
        rules.check_open(row["stage"])
        if row["stage"] != "assessing":
            raise rules.Conflict(f"the opportunity is {row['stage']}, not assessing: the assessment no longer applies")
        changed = sorted(field for field, value in compared.items() if row[field] != value)
        if changed:
            raise rules.Conflict(f"the opportunity's {' and '.join(changed)} changed since the assessment read them")
        if recommendation != "consent_missing" and not row["bureau_consent_at"]:
            raise rules.Conflict("no bureau consent is recorded: the bureau may not be queried")
        if recommendation == "consent_missing" and row["bureau_consent_at"]:
            raise rules.Conflict("the bureau consent is recorded now: this assessment found none and no longer applies;"
                                 " ask for the assessment again")
        if target and may_move:
            may_move(row["stage"], target)
        assessment = _rows(
            con,
            "INSERT INTO opportunity_assessments (id, opportunity_id, actor, recommendation, reasons, bureau, rules, agent)"
            " VALUES (:id, :opportunity_id, :actor, :recommendation, CAST(:reasons AS jsonb), CAST(:bureau AS jsonb),"
            f" CAST(:rules AS jsonb), CAST(:agent AS jsonb)) RETURNING {ASSESSMENT_COLUMNS}",
            id=assessment_id or uuid.uuid4(), opportunity_id=opportunity_id, actor=actor, recommendation=recommendation,
            reasons=json.dumps(reasons), bureau=json.dumps(bureau), rules=json.dumps(rule_outcome), agent=json.dumps(agent),
        )[0]
        _event(con, opportunity_id, actor, "assessed", {"assessment_id": str(assessment["id"]), "recommendation": recommendation,
                                                        "reasons": [r["code"] for r in reasons]})
        if target:
            # A paused opportunity keeps why: the assessment's reasons.
            reason_code, reason_note = reasons[0]["code"], "; ".join(r["detail"] for r in reasons)[:1000]
            rules.check_stage_change(row["stage"], target, reason_code, reason_note, row["opted_out"])
            row = _set(con, opportunity_id, {"stage": target, "reason_code": reason_code, "reason_note": reason_note})
            _event(con, opportunity_id, actor, "stage", {"reason_code": reason_code}, from_stage="assessing", to_stage=target)
    return assessment, row


def assessments(con: pg8000.native.Connection, opportunity_id: uuid.UUID) -> list[dict]:
    """The opportunity's assessments, newest first."""
    get(con, opportunity_id)
    return _rows(con, f"SELECT {ASSESSMENT_COLUMNS} FROM opportunity_assessments WHERE opportunity_id = :id"
                      " ORDER BY at DESC, id", id=opportunity_id)


def events(con: pg8000.native.Connection, opportunity_id: uuid.UUID) -> list[dict]:
    get(con, opportunity_id)
    return _rows(con, "SELECT * FROM opportunity_events WHERE opportunity_id = :id ORDER BY id", id=opportunity_id)


def _now(con: pg8000.native.Connection):
    # The database clock, the same one that sets created_at and updated_at.
    return con.run("SELECT now()")[0][0]
