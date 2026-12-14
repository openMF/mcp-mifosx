# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
"""API tests against a real Postgres database (see conftest.py)."""

import base64
import datetime
import hashlib
import json
import threading
import time
import uuid

import pytest
from fastapi.routing import APIRoute

import app
import store

ANA = {
    "channel": "whatsapp",
    "full_name": "Ana López",
    "phone": "+52 55 1234-5678",
    "requested_amount": 15000,
    "currency": "MXN",
    "term_months": 12,
    "productive_use": "Inventory for a grocery store",
}


def create(client, body=None, headers=None):
    response = client.post("/opportunities", json=body or ANA, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def lead(client, body=None, headers=None):
    """A lead through intake (POST /opportunities/intake): its answer."""
    response = client.post("/opportunities/intake", json=body or ANA, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def move(client, opportunity, stage, headers=None, **reason):
    return client.post(f"/opportunities/{opportunity['id']}/stage", json={"stage": stage, **reason}, headers=headers)


def action(client, opportunity, path):
    return client.post(f"/opportunities/{opportunity['id']}/{path}")


def events(client, opportunity):
    response = client.get(f"/opportunities/{opportunity['id']}/events")
    assert response.status_code == 200, response.text
    return response.json()["events"]


def test_health(client):
    assert client.get("/health").json() == {"status": "UP"}


# --- Create -------------------------------------------------------------------

def test_create_starts_new_with_a_generated_external_id(client):
    opportunity = create(client)
    assert opportunity["stage"] == "new"
    assert opportunity["external_id"] == f"opp-{opportunity['id']}"
    assert opportunity["phone"] == "+525512345678"
    assert opportunity["requested_amount"] == "15000.00"
    assert opportunity["opted_out"] is False
    assert opportunity["bureau_consent_at"] is None


def test_create_keeps_a_given_external_id_and_refuses_a_duplicate(client):
    assert create(client, {**ANA, "external_id": "lead-42"})["external_id"] == "lead-42"
    response = client.post("/opportunities", json={**ANA, "external_id": "lead-42"})
    assert response.status_code == 409
    assert "lead-42" in response.json()["detail"]


def test_create_normalizes_national_id_and_currency(client):
    opportunity = create(client, {"channel": "web", "national_id": " goma850101hdfrrn09 ", "requested_amount": "2500.5", "currency": "mxn",
                                  "full_name": "  Beto Ruiz ", "email": " beto@example.com "})
    assert (opportunity["full_name"], opportunity["email"]) == ("Beto Ruiz", "beto@example.com")
    assert opportunity["national_id"] == "GOMA850101HDFRRN09"
    assert opportunity["currency"] == "MXN"
    assert opportunity["requested_amount"] == "2500.50"


@pytest.mark.parametrize("body", [
    {"channel": "web", "requested_amount": 1000},
    {"channel": "web", "full_name": "   "},
    {"channel": "web", "email": "not-an-email"},
    {"channel": "web", "currency": "MX", "requested_amount": 10},
    {"channel": "Web"},
    {"full_name": "No channel"},
    {"channel": "web", "phone": "55-12ab"},
    {"channel": "web", "requested_amount": "10.005", "currency": "MXN"},
    {"channel": "web", "term_months": 0},
    {"channel": "web", "stage": "qualified"},
    {"channel": "web", "bureau_consent_at": "2026-10-01T00:00:00Z"},
])
def test_create_rejects_invalid_or_non_editable_input(client, body):
    assert client.post("/opportunities", json=body).status_code == 422


# --- Read and search ----------------------------------------------------------

def test_an_unknown_opportunity_is_404(client):
    assert client.get(f"/opportunities/{uuid.uuid4()}").status_code == 404


def test_search_filters_and_order(client):
    ana = create(client)
    beto = create(client, {"channel": "web", "phone": "5512345678", "national_id": "ABC123"})
    assert move(client, beto, "contacting").status_code == 200

    def found(**query):
        response = client.get("/opportunities", params=query)
        assert response.status_code == 200, response.text
        return [o["id"] for o in response.json()["opportunities"]]

    assert found(phone="+52 (55) 1234 5678") == [ana["id"]]
    assert found(national_id="abc123") == [beto["id"]]
    assert found(stage="contacting") == [beto["id"]]
    assert found(external_id=ana["external_id"]) == [ana["id"]]
    assert found() == [beto["id"], ana["id"]]
    assert found(limit=1) == [beto["id"]]


def test_search_limit_is_at_most_200(client):
    assert client.get("/opportunities", params={"limit": 201}).status_code == 422


# --- Intake -------------------------------------------------------------------

ANA_CURP = "LOGA850101MDFPRN09"


def trail(client, opportunity):
    return [(e["action"], e["actor"], e["from_stage"], e["to_stage"], e["detail"]) for e in events(client, opportunity)]


def test_intake_records_a_new_lead(client, intake):
    answer = lead(client, {**ANA, "national_id": ANA_CURP, "external_id": "web-1"}, headers=intake)
    assert (answer["outcome"], answer["duplicate_of"]) == ("created", None)
    assert (answer["opportunity"]["stage"], answer["opportunity"]["external_id"]) == ("new", "web-1")
    assert [t[:4] for t in trail(client, answer["opportunity"])] == [("created", "intake", None, "new")]


def test_intake_discards_a_lead_nobody_can_contact(client, intake):
    answer = lead(client, {"channel": "web", "full_name": "No Contact"}, headers=intake)
    opportunity = answer["opportunity"]
    assert (answer["outcome"], opportunity["stage"], opportunity["reason_code"], opportunity["reason_note"]) == \
        ("discarded", "discarded", "no_contact", "No phone or email")
    assert trail(client, opportunity)[1] == ("stage", "intake", "new", "discarded", {"reason_code": "no_contact"})


def test_intake_pauses_the_same_person_naming_the_match(client, intake):
    first = create(client, {**ANA, "national_id": ANA_CURP, "external_id": "web-1"})
    # The same CURP and the phone however typed: matched on the CURP first
    answer = lead(client, {**ANA, "national_id": ANA_CURP.lower(), "phone": "+525512345678"}, headers=intake)
    opportunity = answer["opportunity"]
    assert (answer["outcome"], answer["duplicate_of"]) == ("possible_duplicate", {"external_id": "web-1", "on": "national_id"})
    assert (opportunity["stage"], opportunity["reason_code"], opportunity["reason_note"]) == \
        ("paused", "possible_duplicate", "Matches web-1 on national_id")
    assert trail(client, opportunity)[1] == ("stage", "intake", "new", "paused", {"reason_code": "possible_duplicate"})
    # Another CURP with the same phone: matched on the phone, the newest open or paused match
    answer = lead(client, {**ANA, "national_id": "GOMA850101HDFRRN09"}, headers=intake)
    assert answer["duplicate_of"] == {"external_id": opportunity["external_id"], "on": "phone"}
    assert client.get(f"/opportunities/{first['id']}").json()["stage"] == "new"


def test_a_registered_or_discarded_match_is_no_duplicate(client, intake):
    registered = create(client, {**ANA, "national_id": ANA_CURP})
    move(client, registered, "qualified")
    assert client.post(f"/opportunities/{registered['id']}/registration",
                       json={"fineract_client_id": 7, "fineract_loan_id": 14}).status_code == 200
    discarded = create(client, {**ANA, "national_id": ANA_CURP})
    move(client, discarded, "discarded", reason_code="not_interested")
    assert lead(client, {**ANA, "national_id": ANA_CURP}, headers=intake)["outcome"] == "created"


def test_a_known_external_id_is_already_received_and_nothing_changes(client, intake):
    first = lead(client, {**ANA, "external_id": "web-1"}, headers=intake)["opportunity"]
    again = lead(client, {**ANA, "external_id": "web-1", "full_name": "Ana María López"}, headers=intake)
    assert (again["outcome"], again["opportunity"], again["duplicate_of"]) == ("already_received", first, None)
    assert len(client.get("/opportunities").json()["opportunities"]) == 1
    assert [e["action"] for e in events(client, first)] == ["created"]


def test_intake_refuses_what_create_refuses(client, intake):
    response = client.post("/opportunities/intake", json={**ANA, "currency": None}, headers=intake)
    assert response.status_code == 422
    assert client.post("/opportunities/intake", json={"full_name": "No Channel"}, headers=intake).status_code == 422
    assert client.get("/opportunities").json()["opportunities"] == []


def test_an_officer_may_record_a_lead(client):
    answer = lead(client, headers={"X-Actor": "maria"})
    assert events(client, answer["opportunity"])[0]["actor"] == "officer:maria"


def test_intake_waits_for_another_lead_of_the_same_person(client):
    """While another transaction holds the CURP's lock, a lead with that CURP waits; it then sees
    what that transaction created, and is paused as its duplicate."""
    blocker = store.connect()
    blocker.run("START TRANSACTION")
    blocker.run("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))", key=f"national_id:{ANA_CURP}")
    answered = {}

    def intake_it():
        con = store.connect()
        try:
            answered["lead"] = store.intake(con, {"channel": "web", "national_id": ANA_CURP, "email": "b@example.com"}, "intake")
        finally:
            con.close()
    waiting = threading.Thread(target=intake_it)
    waiting.start()
    time.sleep(1)
    assert waiting.is_alive() and not answered, "the lead waits for the lock"
    first = store._insert(blocker, {"channel": "web", "national_id": ANA_CURP, "phone": "5511112222",
                                    "external_id": "web-first"}, "intake")
    blocker.run("COMMIT")
    blocker.close()
    waiting.join(10)
    outcome, opportunity, duplicate_of = answered["lead"]
    assert (outcome, opportunity["stage"], duplicate_of) == ("possible_duplicate", "paused",
                                                             {"external_id": first["external_id"], "on": "national_id"})


def at_once(n, call):
    """n calls of call(con), each on its own connection, started together."""
    barrier, results = threading.Barrier(n), [None] * n

    def go(i):
        con = store.connect()
        try:
            barrier.wait()
            results[i] = call(con, i)
        finally:
            con.close()
    threads = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    return results


def test_leads_of_one_person_at_once_leave_one_new(client):
    # In rounds: without the locks, one round seldom lands two leads in the window
    for r in range(10):
        curp, phone = f"LOGA8501{r:02d}MDFPRN09", f"55123456{r:02d}"
        results = at_once(4, lambda con, i: store.intake(
            con, {"channel": "web", "national_id": curp, "phone": phone, "external_id": f"web-{r}-{i}"}, "intake"))
        assert sorted(outcome for outcome, _, _ in results) == ["created", *["possible_duplicate"] * 3], r
        found = client.get("/opportunities", params={"national_id": curp}).json()["opportunities"]
        assert sorted(o["stage"] for o in found) == ["new", "paused", "paused", "paused"], r


def test_one_lead_sent_at_once_is_recorded_once_and_never_refused(client):
    results = at_once(4, lambda con, i: store.intake(
        con, {"channel": "web", "national_id": ANA_CURP, "phone": "5512345678", "external_id": "web-1"}, "intake"))
    assert sorted(outcome for outcome, _, _ in results) == ["already_received"] * 3 + ["created"]
    assert len({str(o["id"]) for _, o, _ in results}) == 1
    assert len(client.get("/opportunities").json()["opportunities"]) == 1


# --- Edit ---------------------------------------------------------------------

def test_edit_changes_fields_and_audits_only_their_names(client):
    opportunity = create(client)
    response = client.patch(f"/opportunities/{opportunity['id']}", json={"email": "ana@example.com", "full_name": "Ana María López"},
                            headers={"X-Actor": "officer-1"})
    assert response.status_code == 200, response.text
    assert response.json()["email"] == "ana@example.com"

    trail = events(client, opportunity)
    assert trail[-1]["action"] == "updated"
    assert trail[-1]["actor"] == "officer:officer-1"
    assert trail[-1]["detail"] == {"fields": ["email", "full_name"]}
    assert "ana@example.com" not in json.dumps(trail)
    assert "López" not in json.dumps(trail)


def test_edit_with_null_clears_a_field(client):
    opportunity = create(client)
    response = client.patch(f"/opportunities/{opportunity['id']}", json={"productive_use": None})
    assert response.json()["productive_use"] is None


@pytest.mark.parametrize("body", [
    {"stage": "qualified"},
    {"external_id": "other"},
    {"channel": "web"},
    {"opted_out": True},
    {"contact_consent_at": "2026-10-01T00:00:00Z"},
    {"reason_code": "duplicate"},
    {"fineract_loan_id": 1},
])
def test_edit_refuses_fields_that_are_not_editable(client, body):
    opportunity = create(client)
    assert client.patch(f"/opportunities/{opportunity['id']}", json=body).status_code == 422


def test_edit_refuses_an_amount_without_currency(client):
    opportunity = create(client, {"channel": "web"})
    response = client.patch(f"/opportunities/{opportunity['id']}", json={"requested_amount": 500})
    assert response.status_code == 422
    assert "currency" in response.json()["detail"]


def test_edit_is_refused_once_final(client):
    opportunity = create(client)
    assert move(client, opportunity, "discarded", reason_code="duplicate").status_code == 200
    assert client.patch(f"/opportunities/{opportunity['id']}", json={"email": "a@b.co"}).status_code == 409


# --- Stage --------------------------------------------------------------------

def test_stages_move_forward_and_back(client):
    opportunity = create(client)
    for stage in ("qualifying", "documents", "assessing", "documents", "qualified"):
        response = move(client, opportunity, stage)
        assert response.status_code == 200, response.text
        assert response.json()["stage"] == stage


def test_pause_needs_a_reason_and_resuming_clears_it(client):
    opportunity = create(client)
    assert move(client, opportunity, "paused").status_code == 422
    paused = move(client, opportunity, "paused", reason_code="no_response", reason_note="Three calls, no answer").json()
    assert (paused["reason_code"], paused["reason_note"]) == ("no_response", "Three calls, no answer")

    resumed = move(client, opportunity, "qualifying").json()
    assert (resumed["stage"], resumed["reason_code"], resumed["reason_note"]) == ("qualifying", None, None)
    assert events(client, opportunity)[1]["detail"] == {"reason_code": "no_response"}


def test_registered_is_refused_through_stage(client):
    opportunity = create(client)
    move(client, opportunity, "qualified")
    assert move(client, opportunity, "registered").status_code == 409


def test_contacting_is_refused_while_opted_out(client):
    opportunity = create(client)
    assert action(client, opportunity, "opt-out").status_code == 200
    assert move(client, opportunity, "contacting").status_code == 409
    assert move(client, opportunity, "qualifying").status_code == 200


# --- Consent and opt-out ------------------------------------------------------

def test_consent_is_timestamped_by_los_and_keeps_the_first_time(client):
    opportunity = create(client)
    first = action(client, opportunity, "consents/bureau").json()["bureau_consent_at"]
    assert first is not None
    again = action(client, opportunity, "consents/bureau").json()
    assert again["bureau_consent_at"] == first
    assert again["sat_consent_at"] is None
    assert [e["action"] for e in events(client, opportunity)] == ["created", "consent"]


def test_an_unknown_consent_kind_is_refused(client):
    opportunity = create(client)
    assert action(client, opportunity, "consents/marketing").status_code == 422


def test_consent_is_refused_once_final(client):
    opportunity = create(client)
    move(client, opportunity, "discarded", reason_code="not_interested")
    assert action(client, opportunity, "consents/sat").status_code == 409


def test_opt_out_clears_contact_consent_and_new_consent_lifts_it(client):
    opportunity = create(client)
    assert action(client, opportunity, "consents/contact").json()["contact_consent_at"] is not None

    opted_out = action(client, opportunity, "opt-out").json()
    assert (opted_out["opted_out"], opted_out["contact_consent_at"]) == (True, None)

    consented = action(client, opportunity, "consents/contact").json()
    assert consented["opted_out"] is False
    assert consented["contact_consent_at"] is not None


def test_opt_out_is_allowed_after_discard(client):
    opportunity = create(client)
    move(client, opportunity, "discarded", reason_code="duplicate")
    assert action(client, opportunity, "opt-out").json()["opted_out"] is True


# --- Registration -------------------------------------------------------------

def register(client, opportunity, client_id=7, loan_id=14):
    return client.post(f"/opportunities/{opportunity['id']}/registration",
                       json={"fineract_client_id": client_id, "fineract_loan_id": loan_id})


def test_registration_only_from_qualified(client):
    opportunity = create(client)
    move(client, opportunity, "pre_approved")
    response = register(client, opportunity)
    assert response.status_code == 409
    assert "pre_approved" in response.json()["detail"]


def test_registration_records_the_fineract_ids_once(client):
    opportunity = create(client)
    move(client, opportunity, "qualified")
    registered = register(client, opportunity).json()
    assert (registered["stage"], registered["fineract_client_id"], registered["fineract_loan_id"]) == ("registered", 7, 14)

    assert register(client, opportunity).status_code == 200
    assert register(client, opportunity, loan_id=15).status_code == 409
    assert move(client, opportunity, "qualified").status_code == 409
    assert [e["action"] for e in events(client, opportunity)] == ["created", "stage", "registered"]


# --- Audit trail --------------------------------------------------------------

def test_events_record_actors_and_stage_moves(client, intake):
    opportunity = lead(client, headers=intake)["opportunity"]
    move(client, opportunity, "contacting", headers={"X-Actor": "maria"})
    trail = events(client, opportunity)
    assert [(e["action"], e["actor"], e["from_stage"], e["to_stage"]) for e in trail] == [
        ("created", "intake", None, "new"),
        ("stage", "officer:maria", "new", "contacting"),
    ]


def test_an_officer_without_x_actor_is_recorded_as_officer(client):
    assert events(client, create(client))[0]["actor"] == "officer"
    assert client.post("/opportunities", json=ANA, headers={"X-Actor": "bad/name"}).status_code == 422


def test_events_of_an_unknown_opportunity_are_404(client):
    assert client.get(f"/opportunities/{uuid.uuid4()}/events").status_code == 404


# --- Access -------------------------------------------------------------------

def test_every_route_but_health_needs_a_token(client):
    del client.headers["Authorization"]
    calls = [(method, route.path.replace("{opportunity_id}", str(uuid.uuid4())).replace("{document_id}", str(uuid.uuid4()))
              .replace("{claim_id}", str(uuid.uuid4())).replace("{kind}", "bureau"))
             for route in app.app.routes if isinstance(route, APIRoute) and route.path != "/health"
             for method in route.methods]
    assert len(calls) == 21
    for method, path in calls:
        response = client.request(method, path)
        assert response.status_code == 401, (method, path, response.text)
        assert response.headers["WWW-Authenticate"] == "Bearer"
    for path in ("/health", "/docs", "/openapi.json"):
        assert client.get(path).status_code == 200, path


@pytest.mark.parametrize("authorization", ["Basic b2ZmaWNlcjpvZmZpY2Vy", "Bearer", "Bearer unknown-token-0123456789abcdef0123"])
def test_a_malformed_or_unknown_token_is_401(client, authorization):
    assert client.get("/opportunities", headers={"Authorization": authorization}).status_code == 401


def test_intake_may_only_record_leads(client, intake):
    known = create(client)
    path = f"/opportunities/{known['id']}"
    for method, url, body in [
        ("GET", "/opportunities", None),
        ("POST", "/opportunities", ANA),
        ("GET", path, None),
        ("PATCH", path, {"email": "ana@example.com"}),
        ("POST", f"{path}/stage", {"stage": "discarded", "reason_code": "no_contact"}),
        ("POST", f"{path}/consents/bureau", None),
        ("POST", f"{path}/opt-out", None),
        ("POST", f"{path}/registration", {"fineract_client_id": 7, "fineract_loan_id": 14}),
        ("GET", f"{path}/events", None),
    ]:
        response = client.request(method, url, json=body, headers=intake)
        assert response.status_code == 403, (method, url, response.text)
        assert response.json()["detail"].startswith("intake may not ")
    assert client.get(path).json() == known
    assert [e["action"] for e in events(client, known)] == ["created"]


def test_intake_is_named_by_its_token(client, intake):
    assert events(client, lead(client, headers={**intake, "X-Actor": "intake"})["opportunity"])[0]["actor"] == "intake"
    response = client.post("/opportunities/intake", json={**ANA, "phone": "5598765432"}, headers={**intake, "X-Actor": "maria"})
    assert response.status_code == 403
    assert "X-Actor must be intake or absent" in response.json()["detail"]
    assert len(client.get("/opportunities").json()["opportunities"]) == 1


def test_an_officer_cannot_pass_for_intake(client):
    assert events(client, create(client, headers={"X-Actor": "intake"}))[0]["actor"] == "officer:intake"


def qualifying(client):
    """An opportunity an officer has moved to qualifying."""
    opportunity = create(client)
    assert move(client, opportunity, "qualifying").status_code == 200
    return opportunity


COMPARED = ("stage", "national_id", "full_name", "phone", "requested_amount", "currency", "term_months", "productive_use")


def as_read(client, opportunity):
    """The opportunity's fields a stage move's `compared` holds, as they are now."""
    now = client.get(f"/opportunities/{opportunity['id']}").json()
    return {field: now[field] for field in COMPARED}


def test_eligibility_reads_and_moves_a_qualifying_opportunity_on(client, eligibility):
    opportunity = qualifying(client)
    response = client.get(f"/opportunities/{opportunity['id']}", headers=eligibility)
    assert response.status_code == 200
    assert response.json()["stage"] == "qualifying"
    assert move(client, opportunity, "documents", headers=eligibility, compared=as_read(client, opportunity)).status_code == 200
    assert events(client, opportunity)[-1]["actor"] == "eligibility"


def test_eligibility_pauses_with_a_reason(client, eligibility):
    opportunity = qualifying(client)
    response = move(client, opportunity, "paused", headers=eligibility, reason_code="amount_out_of_range",
                    reason_note="amount 150000.00 above the product's 100000", compared=as_read(client, opportunity))
    assert response.status_code == 200
    assert (response.json()["stage"], response.json()["reason_code"]) == ("paused", "amount_out_of_range")


@pytest.mark.parametrize("stage, target, reason", [
    ("new", "documents", {}),
    ("documents", "paused", {"reason_code": "needs_review"}),
    ("qualifying", "qualified", {}),
    ("qualifying", "discarded", {"reason_code": "not_interested"}),
])
def test_eligibility_may_make_no_other_move(client, eligibility, stage, target, reason):
    opportunity = create(client)
    if stage != "new":
        move(client, opportunity, stage)
    response = move(client, opportunity, target, headers=eligibility, compared=as_read(client, opportunity), **reason)
    assert response.status_code == 403
    assert response.json()["detail"] == "eligibility may only move an opportunity from qualifying to documents or paused"
    assert client.get(f"/opportunities/{opportunity['id']}").json()["stage"] == stage


def test_eligibility_must_send_what_it_read(client, eligibility):
    opportunity = qualifying(client)
    response = move(client, opportunity, "documents", headers=eligibility)
    assert response.status_code == 422
    assert response.json()["detail"] == "eligibility must send compared: the opportunity as its decision read it"
    assert client.get(f"/opportunities/{opportunity['id']}").json()["stage"] == "qualifying"


@pytest.mark.parametrize("edit", [
    {"requested_amount": 150000},
    {"currency": "USD"},
    {"term_months": 24},
    {"national_id": "GOMA850101HDFRRN09"},
    {"full_name": "Ana María López"},
    {"phone": "5598765432"},
    {"productive_use": "A delivery van"},
])
def test_a_move_on_what_changed_since_it_was_read_is_refused(client, eligibility, edit):
    opportunity = qualifying(client)
    read = as_read(client, opportunity)
    assert client.patch(f"/opportunities/{opportunity['id']}", json=edit).status_code == 200
    response = move(client, opportunity, "documents", headers=eligibility, compared=read)
    assert response.status_code == 409
    assert response.json()["detail"] == f"the opportunity's {next(iter(edit))} changed since it was read"
    assert client.get(f"/opportunities/{opportunity['id']}").json()["stage"] == "qualifying"
    assert [e["actor"] for e in events(client, opportunity)].count("eligibility") == 0


def test_the_refusal_names_every_field_that_changed(client, eligibility):
    opportunity = qualifying(client)
    read = as_read(client, opportunity)
    client.patch(f"/opportunities/{opportunity['id']}", json={"term_months": 24, "requested_amount": 150000})
    response = move(client, opportunity, "paused", headers=eligibility, reason_code="needs_review", compared=read)
    assert response.json()["detail"] == "the opportunity's requested_amount and term_months changed since it was read"


def test_a_second_eligibility_move_sees_the_stage_changed_not_a_forbidden_move(client, eligibility):
    opportunity = qualifying(client)
    read = as_read(client, opportunity)
    assert move(client, opportunity, "documents", headers=eligibility, compared=read).status_code == 200
    response = move(client, opportunity, "documents", headers=eligibility, compared=read)
    assert (response.status_code, response.json()["detail"]) == (409, "the opportunity's stage changed since it was read")
    assert [e["actor"] for e in events(client, opportunity)].count("eligibility") == 1


def test_an_amount_is_compared_as_a_number(client, eligibility):
    opportunity = qualifying(client)
    read = {**as_read(client, opportunity), "requested_amount": "15000"}
    assert move(client, opportunity, "documents", headers=eligibility, compared=read).status_code == 200


def test_an_officer_may_move_with_or_without_compared(client):
    opportunity = qualifying(client)
    stale = {**as_read(client, opportunity), "term_months": 6}
    assert move(client, opportunity, "contacting", compared=stale).status_code == 409
    assert move(client, opportunity, "contacting", compared=as_read(client, opportunity)).status_code == 200
    assert move(client, opportunity, "qualifying").status_code == 200


def test_compared_takes_only_what_a_decision_reads(client, eligibility):
    opportunity = qualifying(client)
    response = move(client, opportunity, "documents", headers=eligibility,
                    compared={**as_read(client, opportunity), "email": None})
    assert response.status_code == 422


def test_eligibility_may_not_search_create_edit_consent_opt_out_register_or_read_events(client, eligibility):
    opportunity = qualifying(client)
    path = f"/opportunities/{opportunity['id']}"
    for method, url, body in [
        ("GET", "/opportunities", None),
        ("POST", "/opportunities", ANA),
        ("PATCH", path, {"email": "ana@example.com"}),
        ("POST", f"{path}/consents/bureau", None),
        ("POST", f"{path}/opt-out", None),
        ("POST", f"{path}/registration", {"fineract_client_id": 7, "fineract_loan_id": 14}),
        ("GET", f"{path}/events", None),
    ]:
        response = client.request(method, url, json=body, headers=eligibility)
        assert response.status_code == 403, (method, url, response.text)
        assert response.json()["detail"].startswith("eligibility may not ")
    assert [e["action"] for e in events(client, opportunity)] == ["created", "stage"]
    assert len(client.get("/opportunities").json()["opportunities"]) == 1


# --- Documents ----------------------------------------------------------------

# Two-by-two white images, as Pillow writes them.
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGP8//8/AwMDEwMDAwMDAwAkBgMB/DXemwAAAABJRU5ErkJggg==")
JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/"
    "2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAACAAIDASIAAhEBAxEB/8QA"
    "HwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkK"
    "FhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXG"
    "x8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAEC"
    "AxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOE"
    "hYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD3+iiigD//2Q==")


def upload(client, opportunity, content=PNG, content_type="image/png", kind="curp", headers=None):
    return client.post(f"/opportunities/{opportunity['id']}/documents/{kind}", content=content,
                       headers={"Content-Type": content_type, **(headers or {})})


def documents(client, opportunity):
    response = client.get(f"/opportunities/{opportunity['id']}/documents")
    assert response.status_code == 200, response.text
    return response.json()["documents"]


def opportunity_of(client, opportunity):
    return client.get(f"/opportunities/{opportunity['id']}").json()


def test_a_document_is_kept_with_its_metadata_and_no_check_yet(client):
    opportunity = create(client)
    response = upload(client, opportunity, headers={"X-Actor": "maria"})
    assert response.status_code == 201, response.text
    document = response.json()
    assert (document["kind"], document["content_type"], document["size"]) == ("curp", "image/png", len(PNG))
    assert document["sha256"] == hashlib.sha256(PNG).hexdigest()
    assert (document["uploaded_by"], document["checked_at"], document["check_result"]) == ("officer:maria", None, None)
    assert "content" not in document
    assert events(client, opportunity)[-1]["action"] == "document_added"
    assert events(client, opportunity)[-1]["detail"] == {"document_id": document["id"], "kind": "curp", "size": len(PNG)}


def test_a_jpeg_is_accepted_and_returned_as_uploaded(client):
    opportunity = create(client)
    document = upload(client, opportunity, JPEG, "image/jpeg").json()
    response = client.get(f"/opportunities/{opportunity['id']}/documents/{document['id']}/content")
    assert response.status_code == 200
    assert (response.content, response.headers["content-type"]) == (JPEG, "image/jpeg")
    assert response.headers["cache-control"] == "no-store"


def test_a_jpeg_padded_with_zeros_after_its_end_is_accepted(client):
    assert upload(client, create(client), JPEG + b"\x00" * 16, "image/jpeg").status_code == 201


@pytest.mark.parametrize("content, content_type", [
    (PNG, "application/pdf"),
    (PNG, ""),
    (b"not an image", "image/png"),
    (JPEG, "image/png"),
    (PNG, "image/jpeg"),
    (b"", "image/png"),
    (PNG[:16] + b"\x00" * 64, "image/png"),
    (PNG[:-12], "image/png"),
    (PNG + b"trailing", "image/png"),
    (JPEG[:-2], "image/jpeg"),
])
def test_only_a_complete_png_or_jpeg_image_is_accepted(client, content, content_type):
    opportunity = create(client)
    assert upload(client, opportunity, content, content_type).status_code == 415
    assert documents(client, opportunity) == []


def test_a_document_over_5_mb_is_refused(client):
    opportunity = create(client)
    assert upload(client, opportunity, PNG + b"\x00" * (5 * 1024 * 1024)).status_code == 413
    assert documents(client, opportunity) == []


def test_an_unknown_kind_an_unknown_opportunity_and_a_final_one_are_refused(client):
    opportunity = create(client)
    assert upload(client, opportunity, kind="passport").status_code == 422
    assert upload(client, {"id": str(uuid.uuid4())}).status_code == 404
    move(client, opportunity, "discarded", reason_code="duplicate")
    assert upload(client, opportunity).status_code == 409


def test_documents_are_listed_newest_first_without_images(client):
    opportunity = create(client)
    first = upload(client, opportunity).json()
    second = upload(client, opportunity, JPEG, "image/jpeg").json()
    listed = documents(client, opportunity)
    assert [d["id"] for d in listed] == [second["id"], first["id"]]
    assert all("content" not in d for d in listed)


# --- Document checks ----------------------------------------------------------

def in_documents(client, body=None):
    """An opportunity an officer has moved to documents, with a document uploaded."""
    opportunity = create(client, body)
    assert move(client, opportunity, "documents").status_code == 200
    return opportunity, upload(client, opportunity).json()


def check(client, opportunity, document, body, headers=None):
    """Records a check, comparing the opportunity's CURP and name as created."""
    body = {"compared": {"national_id": opportunity.get("national_id"), "full_name": opportunity.get("full_name")}, **body}
    return client.post(f"/opportunities/{opportunity['id']}/documents/{document['id']}/check", json=body, headers=headers)


def test_a_check_is_kept_on_the_document_and_audited_without_what_was_read(client):
    opportunity, document = in_documents(client)
    body = {"result": "request_document", "reasons": [{"code": "expired", "detail": "issued 45 days ago (at most 30)"}],
            "extracted": {"curpClave": "LOPA800101MDFRRN09", "fullName": "ANA LOPEZ", "civilRegistryVerified": True, "confidence": 0.9}}
    response = check(client, opportunity, document, body)
    assert response.status_code == 200, response.text
    checked, after = response.json()["document"], response.json()["opportunity"]
    assert (checked["check_result"], checked["check_reasons"], checked["extracted"]) == (body["result"], body["reasons"], body["extracted"])
    assert checked["checked_at"] is not None
    assert after["stage"] == "documents"
    trail = events(client, opportunity)
    assert trail[-1]["detail"] == {"document_id": document["id"], "result": "request_document"}
    assert "LOPA800101MDFRRN09" not in json.dumps(trail)


def test_a_valid_check_moves_the_opportunity_on_in_the_same_request(client):
    opportunity, document = in_documents(client)
    response = check(client, opportunity, document, {"result": "valid"}, headers={"X-Actor": "maria"})
    assert (response.status_code, response.json()["opportunity"]["stage"]) == (200, "assessing")
    assert [(e["actor"], e["action"], e["to_stage"]) for e in events(client, opportunity)[-2:]] == [
        ("officer:maria", "document_checked", None), ("officer:maria", "stage", "assessing")]


def test_a_mismatch_pauses_the_opportunity_with_the_reasons(client):
    opportunity, document = in_documents(client)
    reasons = [{"code": "curp_mismatch", "detail": "the CURP on the document is not the opportunity's"},
               {"code": "not_certified", "detail": "not certified"}]
    after = check(client, opportunity, document, {"result": "document_mismatch", "reasons": reasons}).json()["opportunity"]
    assert (after["stage"], after["reason_code"]) == ("paused", "document_mismatch")
    assert after["reason_note"] == "the CURP on the document is not the opportunity's; not certified"


def test_a_check_is_refused_once_a_newer_document_was_uploaded(client):
    opportunity, older = in_documents(client)
    upload(client, opportunity, JPEG, "image/jpeg")
    response = check(client, opportunity, older, {"result": "valid"})
    assert response.status_code == 409
    assert "newer document" in response.json()["detail"]
    assert [d["check_result"] for d in documents(client, opportunity)] == [None, None]
    assert opportunity_of(client, opportunity)["stage"] == "documents"


@pytest.mark.parametrize("change", [{"national_id": "GOMA850101HDFRRN09"}, {"full_name": "Gonzalo Martinez Ruiz"}])
def test_a_check_is_refused_once_the_curp_or_name_changed(client, change):
    opportunity, document = in_documents(client, {**ANA, "national_id": "LOPA800101MDFRRN09"})
    client.patch(f"/opportunities/{opportunity['id']}", json=change)
    response = check(client, opportunity, document, {"result": "valid"})
    assert response.status_code == 409
    assert next(iter(change)) in response.json()["detail"]
    assert documents(client, opportunity)[0]["check_result"] is None
    assert opportunity_of(client, opportunity)["stage"] == "documents"


@pytest.mark.parametrize("stage, reason", [("qualifying", {}), ("assessing", {}), ("discarded", {"reason_code": "duplicate"})])
def test_a_check_is_refused_outside_documents(client, stage, reason):
    opportunity, document = in_documents(client)
    move(client, opportunity, stage, **reason)
    assert check(client, opportunity, document, {"result": "valid"}).status_code == 409
    assert documents(client, opportunity)[0]["check_result"] is None


def test_the_same_check_again_changes_nothing(client):
    opportunity, document = in_documents(client)
    reasons = [{"code": "name_mismatch", "detail": "another name"}]
    first = check(client, opportunity, document, {"result": "document_mismatch", "reasons": reasons})
    trail = events(client, opportunity)
    again = check(client, opportunity, document, {"result": "document_mismatch", "reasons": reasons})
    assert (first.status_code, again.status_code) == (200, 200)
    assert again.json()["opportunity"]["stage"] == "paused"
    assert events(client, opportunity) == trail


def test_the_same_result_with_other_values_read_is_a_new_check(client):
    opportunity, document = in_documents(client)
    reasons = [{"code": "expired", "detail": "issued 45 days ago (at most 30)"}]
    first = check(client, opportunity, document, {"result": "request_document", "reasons": reasons, "extracted": {"issueDate": "2026-09-01"}})
    again = check(client, opportunity, document, {"result": "request_document", "reasons": reasons, "extracted": {"issueDate": "2026-09-02"}})
    assert (first.status_code, again.status_code) == (200, 200)
    assert again.json()["document"]["extracted"] == {"issueDate": "2026-09-02"}
    assert len([e for e in events(client, opportunity) if e["action"] == "document_checked"]) == 2


def test_values_read_are_compared_as_json(client):
    """true is not 1 (Python's == says it is); key order does not matter."""
    opportunity, document = in_documents(client)
    reasons = [{"code": "not_certified", "detail": "no certification by the civil registry"}]
    body = {"result": "request_document", "reasons": reasons}
    assert check(client, opportunity, document, {**body, "extracted": {"civilRegistryVerified": True, "fullName": "ANA"}}).status_code == 200
    changed = check(client, opportunity, document, {**body, "extracted": {"civilRegistryVerified": 1, "fullName": "ANA"}})
    assert (changed.status_code, changed.json()["document"]["extracted"]["civilRegistryVerified"]) == (200, 1)
    assert len([e for e in events(client, opportunity) if e["action"] == "document_checked"]) == 2
    reordered = check(client, opportunity, document, {**body, "extracted": {"fullName": "ANA", "civilRegistryVerified": 1}})
    assert reordered.status_code == 200
    assert len([e for e in events(client, opportunity) if e["action"] == "document_checked"]) == 2


def test_the_same_check_after_the_curp_or_name_changed_is_refused(client):
    opportunity, document = in_documents(client)
    body = {"result": "request_document", "reasons": [{"code": "unreadable", "detail": "blurred"}]}
    assert check(client, opportunity, document, body).status_code == 200
    assert client.patch(f"/opportunities/{opportunity['id']}", json={"full_name": "Ana María López"}).status_code == 200
    trail = events(client, opportunity)
    again = check(client, opportunity, document, body)
    assert again.status_code == 409
    assert "changed since the check compared them" in again.json()["detail"]
    assert events(client, opportunity) == trail


def test_a_retry_after_the_opportunity_moved_on_and_changed_is_refused(client):
    opportunity, document = in_documents(client)
    assert check(client, opportunity, document, {"result": "valid"}).status_code == 200
    assert client.patch(f"/opportunities/{opportunity['id']}", json={"full_name": "Ana María López"}).status_code == 200
    assert check(client, opportunity, document, {"result": "valid"}).status_code == 409
    assert (documents(client, opportunity)[0]["check_result"], opportunity_of(client, opportunity)["stage"]) == ("valid", "assessing")


@pytest.mark.parametrize("body", [
    {"result": "approved"},
    {"result": "valid", "reasons": [{"code": "Not A Code", "detail": "x"}]},
    {"result": "valid", "extracted": {"bad key!": "x"}},
    {"result": "valid", "extracted": {"fullName": "x" * 201}},
    {"result": "valid", "extracted": {"nested": {"a": 1}}},
    {"result": "valid", "stage": "assessing"},
    {"result": "valid", "compared": None},
    {"result": "valid", "compared": {"national_id": "X", "full_name": "Y", "phone": "1"}},
])
def test_a_check_is_validated(client, body):
    opportunity, document = in_documents(client)
    assert check(client, opportunity, document, body).status_code == 422
    assert documents(client, opportunity)[0]["check_result"] is None


def test_another_opportunitys_document_is_404(client):
    owner, document = in_documents(client)
    other, _ = in_documents(client)
    assert check(client, other, document, {"result": "valid"}).status_code == 404
    assert client.get(f"/opportunities/{other['id']}/documents/{document['id']}/content").status_code == 404


def test_identity_reads_the_document_and_records_its_check_and_move(client, identity):
    opportunity, document = in_documents(client)
    path = f"/opportunities/{opportunity['id']}"
    assert client.get(path, headers=identity).status_code == 200
    assert [d["id"] for d in client.get(f"{path}/documents", headers=identity).json()["documents"]] == [document["id"]]
    assert client.get(f"{path}/documents/{document['id']}/content", headers=identity).content == PNG
    response = check(client, opportunity, document, {"result": "valid"}, headers=identity)
    assert (response.status_code, response.json()["opportunity"]["stage"]) == (200, "assessing")
    assert [e["actor"] for e in events(client, opportunity)[-2:]] == ["identity", "identity"]


@pytest.mark.parametrize("stage, target", [("qualifying", "documents"), ("documents", "qualified"), ("documents", "discarded")])
def test_identity_may_make_no_other_move(client, identity, stage, target):
    opportunity = create(client)
    move(client, opportunity, stage)
    reason = {"reason_code": "duplicate"} if target == "discarded" else {}
    response = move(client, opportunity, target, headers=identity, **reason)
    assert response.status_code == 403
    assert response.json()["detail"] == "identity may only move an opportunity from documents to assessing or paused"


def test_identity_may_not_upload_search_create_edit_consent_or_read_events(client, identity):
    opportunity, _ = in_documents(client)
    path = f"/opportunities/{opportunity['id']}"
    assert upload(client, opportunity, headers=identity).status_code == 403
    for method, url, body in [
        ("GET", "/opportunities", None),
        ("POST", "/opportunities", ANA),
        ("PATCH", path, {"email": "ana@example.com"}),
        ("POST", f"{path}/consents/bureau", None),
        ("GET", f"{path}/events", None),
    ]:
        response = client.request(method, url, json=body, headers=identity)
        assert response.status_code == 403, (method, url, response.text)
        assert response.json()["detail"].startswith("identity may not ")
    assert len(documents(client, opportunity)) == 1


def test_intake_and_eligibility_may_not_touch_documents(client, intake, eligibility):
    opportunity, document = in_documents(client)
    path = f"/opportunities/{opportunity['id']}/documents"
    for headers in (intake, eligibility):
        assert upload(client, opportunity, headers=headers).status_code == 403
        assert client.get(path, headers=headers).status_code == 403
        assert client.get(f"{path}/{document['id']}/content", headers=headers).status_code == 403
        assert check(client, opportunity, document, {"result": "valid"}, headers=headers).status_code == 403
    assert documents(client, opportunity)[0]["check_result"] is None


# --- Registration by the registration workflow --------------------------------

def qualified_opportunity(client):
    opportunity = create(client, {**ANA, "national_id": "LOPA800101MDFRRN09"})
    assert move(client, opportunity, "qualified").status_code == 200
    return opportunity


def read_for_registration(opportunity):
    """The fields the registration workflow makes the loan application from."""
    return {key: opportunity[key] for key in ("national_id", "full_name", "requested_amount", "currency", "term_months")}


def registration_of(client, opportunity, headers=None, **compared):
    return client.post(f"/opportunities/{opportunity['id']}/registration", headers=headers, json={
        "fineract_client_id": 7, "fineract_loan_id": 14, "compared": {**read_for_registration(opportunity), **compared}})


def test_registration_reads_the_opportunity_its_documents_and_trail_and_registers_it(client, registration):
    opportunity = qualified_opportunity(client)
    path = f"/opportunities/{opportunity['id']}"
    for url in (path, f"{path}/documents", f"{path}/events"):
        assert client.get(url, headers=registration).status_code == 200, url
    response = registration_of(client, opportunity, headers=registration)
    assert (response.status_code, response.json()["stage"]) == (200, "registered")
    assert events(client, opportunity)[-1]["actor"] == "registration"


@pytest.mark.parametrize("change", [
    {"requested_amount": 16000},
    {"currency": "USD"},
    {"term_months": 24},
    {"full_name": "Ana María López"},
    {"national_id": "GOMA850101HDFRRN09"},
])
def test_a_registration_is_refused_once_what_it_was_made_from_changed(client, change):
    opportunity = qualified_opportunity(client)
    assert client.patch(f"/opportunities/{opportunity['id']}", json=change).status_code == 200
    response = registration_of(client, opportunity)
    assert response.status_code == 409
    assert next(iter(change)) in response.json()["detail"]
    assert opportunity_of(client, opportunity)["stage"] == "qualified"


def test_the_same_registration_again_changes_nothing(client, registration):
    opportunity = qualified_opportunity(client)
    assert registration_of(client, opportunity, headers=registration).status_code == 200
    trail = events(client, opportunity)
    assert registration_of(client, opportunity, headers=registration).status_code == 200
    assert events(client, opportunity) == trail


def test_registration_reads_the_image_it_attaches_in_fineract(client, registration):
    opportunity, document = in_documents(client)
    response = client.get(f"/opportunities/{opportunity['id']}/documents/{document['id']}/content", headers=registration)
    assert (response.status_code, response.content) == (200, PNG)


def test_registration_may_not_move_edit_consent_upload_search_or_check(client, registration):
    opportunity, document = in_documents(client)
    path = f"/opportunities/{opportunity['id']}"
    assert move(client, opportunity, "assessing", headers=registration).status_code == 403
    assert upload(client, opportunity, headers=registration).status_code == 403
    for method, url, body in [
        ("GET", "/opportunities", None),
        ("POST", "/opportunities", ANA),
        ("PATCH", path, {"email": "ana@example.com"}),
        ("POST", f"{path}/consents/bureau", None),
        ("POST", f"{path}/opt-out", None),
        ("POST", f"{path}/documents/{document['id']}/check", {"result": "valid", "compared": {"national_id": None, "full_name": None}}),
    ]:
        response = client.request(method, url, json=body, headers=registration)
        assert response.status_code == 403, (method, url, response.text)
        assert response.json()["detail"].startswith("registration may not ")
    assert opportunity_of(client, opportunity)["stage"] == "documents"


# --- Registration's claim, while it writes to Fineract ----------------------------

UNDER_WAY = "registration in Fineract is under way"
# A claim refused while another run's is live and running
RUNNING = "another registration of this opportunity is under way, until "


def claim(client, opportunity, headers):
    return client.post(f"/opportunities/{opportunity['id']}/registration/claim", headers=headers)


def release(client, opportunity, claim_id, headers, reason_code=None):
    query = f"?reason_code={reason_code}" if reason_code else ""
    return client.delete(f"/opportunities/{opportunity['id']}/registration/claim/{claim_id}{query}", headers=headers)


def keep(client, opportunity, claim_id, headers, reason_code=None):
    query = f"?reason_code={reason_code}" if reason_code else ""
    return client.post(f"/opportunities/{opportunity['id']}/registration/claim/{claim_id}/keep{query}", headers=headers)


def pend(client, opportunity, claim_id, headers):
    return client.post(f"/opportunities/{opportunity['id']}/registration/claim/{claim_id}/pending", headers=headers)


def reconcile(client, opportunity, reason_code="no_loan_in_fineract", headers=None, runs="read"):
    """An officer's reconcile; `runs` is the opportunity's registration_runs as read before checking Fineract:
    read now by default, None to leave it out."""
    if runs == "read":
        runs = opportunity_of(client, opportunity)["registration_runs"]
    query = {"reason_code": reason_code, "registration_runs": runs}
    return client.post(f"/opportunities/{opportunity['id']}/registration/reconcile", headers=headers,
                       params={k: v for k, v in query.items() if v is not None})


def claims_of(opportunity):
    """The opportunity's claims in the LOS, live or not: (running, claimed_until), oldest first."""
    con = store.connect()
    try:
        return [tuple(row) for row in con.run("SELECT running, claimed_until FROM opportunity_registration_claims"
                                              " WHERE opportunity_id = :id ORDER BY claimed_until",
                                              id=uuid.UUID(opportunity["id"]))]
    finally:
        con.close()


def expire_claim(opportunity):
    """The claims of a run that died, once their time is up."""
    con = store.connect()
    try:
        opportunity_id = uuid.UUID(opportunity["id"])
        con.run("UPDATE opportunity_registration_claims SET claimed_until = now() - interval '1 second'"
                " WHERE opportunity_id = :id", id=opportunity_id)
        con.run("UPDATE opportunities SET registration_claimed_until = now() - interval '1 second' WHERE id = :id", id=opportunity_id)
    finally:
        con.close()


def test_a_claim_refuses_every_move_and_an_edit_of_what_registration_compares(client, registration):
    opportunity = qualified_opportunity(client)
    response = claim(client, opportunity, registration)
    assert response.status_code == 200, response.text
    claimed = response.json()
    assert uuid.UUID(claimed["claim_id"])
    assert claimed["opportunity"]["registration_claimed_until"] == claimed["claimed_until"]
    for stage, reason in (("discarded", {"reason_code": "not_interested"}), ("paused", {"reason_code": "waiting"}),
                          ("pre_approved", {})):
        response = move(client, opportunity, stage, **reason)
        assert response.status_code == 409, stage
        assert response.json()["detail"].startswith(UNDER_WAY)
    for change in ({"national_id": "LOPA800101MDFRRN08"}, {"full_name": "Ana López García"}, {"requested_amount": 16000},
                   {"currency": "USD"}, {"term_months": 24}):
        response = client.patch(f"/opportunities/{opportunity['id']}", json=change)
        assert response.status_code == 409, change
        assert response.json()["detail"].startswith(UNDER_WAY)
    assert opportunity_of(client, opportunity)["stage"] == "qualified"
    claimed_event = [e for e in events(client, opportunity) if e["action"] == "registration_claimed"]
    assert [(e["actor"], set(e["detail"])) for e in claimed_event] == [("registration", {"until"})]


def test_a_claim_leaves_contact_details_consents_opt_out_and_uploads_alone(client, registration):
    opportunity = qualified_opportunity(client)
    assert claim(client, opportunity, registration).status_code == 200
    path = f"/opportunities/{opportunity['id']}"
    edit = {"email": "ana@example.com", "phone": "+52 55 1234-0000", "productive_use": "Inventory and a fridge"}
    assert client.patch(path, json=edit).status_code == 200
    assert client.post(f"{path}/consents/bureau").status_code == 200
    assert upload(client, opportunity).status_code == 201
    assert client.post(f"{path}/opt-out").status_code == 200


def test_recording_the_registration_clears_the_claim(client, registration):
    opportunity = qualified_opportunity(client)
    assert claim(client, opportunity, registration).status_code == 200
    assert registration_of(client, opportunity, headers=registration).status_code == 200
    registered = opportunity_of(client, opportunity)
    assert (registered["stage"], registered["registration_claimed_until"]) == ("registered", None)


def test_a_released_claim_frees_the_opportunity(client, registration):
    opportunity = qualified_opportunity(client)
    claim_id = claim(client, opportunity, registration).json()["claim_id"]
    response = release(client, opportunity, claim_id, registration, reason_code="needs_review")
    assert response.status_code == 200, response.text
    assert response.json()["registration_claimed_until"] is None
    released = [e for e in events(client, opportunity) if e["action"] == "registration_released"]
    assert [e["detail"] for e in released] == [{"reason_code": "needs_review"}]
    assert move(client, opportunity, "discarded", reason_code="not_interested").status_code == 200


def test_one_run_registers_at_a_time(client, registration):
    """Registration asked twice at once: the second run is refused before it writes anything to Fineract."""
    opportunity = qualified_opportunity(client)
    first = claim(client, opportunity, registration).json()
    trail = events(client, opportunity)
    response = claim(client, opportunity, registration)
    assert response.status_code == 409
    until = datetime.datetime.fromisoformat(first["claimed_until"]).astimezone(datetime.timezone.utc)
    assert response.json()["detail"] == f"{RUNNING}{until:%H:%M:%S} UTC or until it finishes"
    # Nothing recorded: no claim, no event
    assert (len(claims_of(opportunity)), events(client, opportunity)) == (1, trail)
    # Once the first run's claim is released, another run may claim it
    assert release(client, opportunity, first["claim_id"], registration, reason_code="error").status_code == 200
    assert claim(client, opportunity, registration).status_code == 200


def test_an_expired_running_claim_does_not_refuse_a_claim(client, registration):
    """A run that died holds the opportunity no longer than its claim."""
    opportunity = qualified_opportunity(client)
    assert claim(client, opportunity, registration).status_code == 200
    expire_claim(opportunity)
    assert claim(client, opportunity, registration).status_code == 200


def test_claims_at_once_let_one_run_register(client):
    for r in range(5):
        opportunity = qualified_opportunity(client)
        opportunity_id = uuid.UUID(opportunity["id"])

        def claim_it(con, i):
            try:
                return store.claim_registration(con, opportunity_id, 900, "registration")[0]
            except store.rules.Conflict as e:
                return str(e)
        results = at_once(4, claim_it)
        claimed = [result for result in results if isinstance(result, uuid.UUID)]
        refused = [result for result in results if isinstance(result, str) and result.startswith(RUNNING)]
        assert (len(claimed), len(refused)) == (1, 3), (r, results)
        assert len(claims_of(opportunity)) == 1, r


def test_a_kept_claim_holds_the_opportunity_and_lets_a_rerun_claim_it(client, registration):
    """A run that failed once its loan application may exist keeps its claim: the opportunity cannot be
    discarded with the loan pending in Fineract, and a registration asked again may claim it and record it."""
    opportunity = qualified_opportunity(client)
    first = claim(client, opportunity, registration).json()
    response = keep(client, opportunity, first["claim_id"], registration, reason_code="error")
    assert response.status_code == 200, response.text
    assert response.json()["registration_claimed_until"] == first["claimed_until"]
    kept = [e for e in events(client, opportunity) if e["action"] == "registration_kept"]
    assert [(e["actor"], e["detail"]) for e in kept] == [("registration", {"reason_code": "error"})]
    for refused in (move(client, opportunity, "discarded", reason_code="not_interested"),
                    client.patch(f"/opportunities/{opportunity['id']}", json={"term_months": 24})):
        assert refused.status_code == 409
        assert refused.json()["detail"].startswith(UNDER_WAY)
    # The rerun claims it; one that stops releases its own claim only, and the kept one still holds
    rerun = claim(client, opportunity, registration)
    assert rerun.status_code == 200, rerun.text
    assert release(client, opportunity, rerun.json()["claim_id"], registration, reason_code="needs_review").status_code == 200
    assert opportunity_of(client, opportunity)["registration_claimed_until"] == first["claimed_until"]
    assert move(client, opportunity, "discarded", reason_code="not_interested").status_code == 409
    # Another rerun records the registration, which ends every claim
    assert claim(client, opportunity, registration).status_code == 200
    assert registration_of(client, opportunity, headers=registration).status_code == 200
    assert (claims_of(opportunity), opportunity_of(client, opportunity)["registration_claimed_until"]) == ([], None)


def test_keeping_an_unknown_released_or_kept_claim_changes_nothing(client, registration):
    opportunity = qualified_opportunity(client)
    other = qualified_opportunity(client)
    others = claim(client, other, registration).json()["claim_id"]
    released = claim(client, opportunity, registration).json()["claim_id"]
    assert release(client, opportunity, released, registration).status_code == 200
    kept = claim(client, opportunity, registration).json()["claim_id"]
    assert keep(client, opportunity, kept, registration).status_code == 200
    trail, held = events(client, opportunity), claims_of(opportunity)
    for claim_id in (str(uuid.uuid4()), released, kept, others):
        response = keep(client, opportunity, claim_id, registration, reason_code="error")
        assert response.status_code == 200, (claim_id, response.text)
    assert (events(client, opportunity), claims_of(opportunity)) == (trail, held)
    # Another opportunity's claim is still running, and still refuses a second claim there
    assert [running for running, _ in claims_of(other)] == [True]
    assert claim(client, other, registration).status_code == 409


def test_an_expired_claim_is_not_kept(client, registration):
    opportunity = qualified_opportunity(client)
    claim_id = claim(client, opportunity, registration).json()["claim_id"]
    expire_claim(opportunity)
    assert keep(client, opportunity, claim_id, registration, reason_code="error").status_code == 200
    assert [running for running, _ in claims_of(opportunity)] == [True]
    assert not [e for e in events(client, opportunity) if e["action"] == "registration_kept"]


def test_a_claim_that_expires_while_its_keep_waits_is_not_kept(client):
    """The keep waits for the opportunity's lock while the claim is live; the claim expires meanwhile, so
    once the keep gets the lock, it is not kept."""
    opportunity = qualified_opportunity(client)
    opportunity_id = uuid.UUID(opportunity["id"])
    con = store.connect()
    try:
        claim_id, claimed = store.claim_registration(con, opportunity_id, 3, "registration")
    finally:
        con.close()
    expires = claimed["registration_claimed_until"]
    blocker = store.connect()
    blocker.run("START TRANSACTION")
    blocker.run("SELECT 1 FROM opportunities WHERE id = :id FOR UPDATE", id=opportunity_id)
    outcome = {}

    def keep_it():
        con = store.connect()
        try:
            outcome["row"] = store.keep_registration(con, opportunity_id, claim_id, "error", "registration")
        except BaseException as e:  # for the test to raise
            outcome["error"] = e
        finally:
            con.close()
    waiting = threading.Thread(target=keep_it)
    # Outside the blocker's transaction, which would see one snapshot of pg_stat_activity
    watcher = store.connect()
    waiting.start()
    try:
        # The keep waits on the opportunity's lock, and the claim is still live then: its transaction
        # began before the claim expired, so now() would have kept it
        for _ in range(100):
            waits = watcher.run("SELECT clock_timestamp(), count(*) FROM pg_stat_activity"
                                " WHERE datname = current_database() AND wait_event_type = 'Lock'")[0]
            if waits[1]:
                break
            time.sleep(0.05)
        assert waits[1] == 1, "the keep never waited for the opportunity's lock"
        assert waits[0] < expires, "the claim expired before the keep waited for the lock"
        # The lock is held until the claim has expired
        while watcher.run("SELECT clock_timestamp()")[0][0] <= expires:
            time.sleep(0.1)
    finally:
        watcher.close()
        blocker.run("COMMIT")
        blocker.close()
        waiting.join(10)
    assert not waiting.is_alive(), "the keep did not finish"
    if "error" in outcome:
        raise outcome["error"]
    assert "row" in outcome
    assert [running for running, _ in claims_of(opportunity)] == [True]
    assert not [e for e in events(client, opportunity) if e["action"] == "registration_kept"]


def test_recording_the_registration_ends_every_claim(client, registration):
    opportunity = qualified_opportunity(client)
    kept = claim(client, opportunity, registration).json()["claim_id"]
    assert keep(client, opportunity, kept, registration, reason_code="error").status_code == 200
    assert claim(client, opportunity, registration).status_code == 200
    assert registration_of(client, opportunity, headers=registration).status_code == 200
    assert (claims_of(opportunity), opportunity_of(client, opportunity)["registration_claimed_until"]) == ([], None)


def test_a_claim_lasts_its_time_from_when_it_gets_the_opportunity(client):
    """A claim that waits for the opportunity's lock is not shortened by the wait."""
    opportunity = qualified_opportunity(client)
    opportunity_id = uuid.UUID(opportunity["id"])
    blocker = store.connect()
    blocker.run("START TRANSACTION")
    blocker.run("SELECT 1 FROM opportunities WHERE id = :id FOR UPDATE", id=opportunity_id)
    claimed = {}

    def claim_it():
        con = store.connect()
        try:
            claimed["opportunity"] = store.claim_registration(con, opportunity_id, 2, "registration")[1]
        finally:
            con.close()
    waiting = threading.Thread(target=claim_it)
    waiting.start()
    time.sleep(1.5)
    unlocked = blocker.run("SELECT clock_timestamp()")[0][0]
    blocker.run("COMMIT")
    blocker.close()
    waiting.join()
    assert claimed["opportunity"]["registration_claimed_until"] - unlocked >= datetime.timedelta(seconds=1.9)


def test_an_expired_claim_no_longer_holds(client, registration):
    opportunity = qualified_opportunity(client)
    assert claim(client, opportunity, registration).status_code == 200
    expire_claim(opportunity)
    assert client.patch(f"/opportunities/{opportunity['id']}", json={"term_months": 24}).status_code == 200
    assert move(client, opportunity, "discarded", reason_code="not_interested").status_code == 200


def test_only_a_qualified_opportunity_is_claimed(client, registration):
    opportunity = create(client, ANA)
    response = claim(client, opportunity, registration)
    assert response.status_code == 409
    assert "only a qualified opportunity" in response.json()["detail"]
    registered = qualified_opportunity(client)
    assert registration_of(client, registered, headers=registration).status_code == 200
    assert claim(client, registered, registration).status_code == 409


def test_only_registration_may_claim_keep_or_release(client, registration, intake, eligibility, identity, assessment):
    opportunity = qualified_opportunity(client)
    for headers in (None, intake, eligibility, identity, assessment):
        response = claim(client, opportunity, headers)
        assert response.status_code == 403, headers
        assert response.json()["detail"].endswith("may not claim an opportunity for registration, and keep, release or mark pending the claim")
    claim_id = claim(client, opportunity, registration).json()["claim_id"]
    for headers in (None, intake, eligibility, identity, assessment):
        assert keep(client, opportunity, claim_id, headers).status_code == 403, headers
        assert release(client, opportunity, claim_id, headers).status_code == 403, headers
        assert pend(client, opportunity, claim_id, headers).status_code == 403, headers
    assert [running for running, _ in claims_of(opportunity)] == [True]
    assert opportunity_of(client, opportunity)["registration_pending"] is False
    assert opportunity_of(client, opportunity)["registration_claimed_until"] is not None


def test_the_claims_are_added_to_a_database_made_before_them(client):
    """An existing sandbox's LOS database gets the claims' table and column when the LOS starts."""
    con = store.connect()
    try:
        con.run("DROP TABLE opportunity_registration_claims")
        con.run("ALTER TABLE opportunities DROP COLUMN registration_claimed_until")
        store.create_schema(con)
        store.create_schema(con)  # and again, as on every start
        columns = {row[0] for row in con.run("SELECT column_name FROM information_schema.columns WHERE table_name = 'opportunities'")}
        tables = {row[0] for row in con.run("SELECT table_name FROM information_schema.tables WHERE table_name LIKE 'opportunit%'")}
    finally:
        con.close()
    assert "registration_claimed_until" in columns
    assert "opportunity_registration_claims" in tables


def test_running_is_added_to_claims_made_before_it(client, registration):
    """An existing sandbox's claims get `running` when the LOS starts, and count as running."""
    opportunity = qualified_opportunity(client)
    assert claim(client, opportunity, registration).status_code == 200
    con = store.connect()
    try:
        con.run("ALTER TABLE opportunity_registration_claims DROP COLUMN running")
        store.create_schema(con)
    finally:
        con.close()
    assert [running for running, _ in claims_of(opportunity)] == [True]
    assert claim(client, opportunity, registration).status_code == 409


# --- A pending registration: its loan application may be in Fineract (#771) ---------

PENDING = "a loan application may be in Fineract for this opportunity"
# Refused to mark pending: the run must not write
ENDED = "this registration's claim has ended"


def pended(client, registration):
    """A qualified opportunity whose registration run marked its claim pending, and the claim."""
    opportunity = qualified_opportunity(client)
    claimed = claim(client, opportunity, registration).json()
    response = pend(client, opportunity, claimed["claim_id"], registration)
    assert response.status_code == 200, response.text
    assert response.json()["registration_pending"] is True
    return opportunity, claimed


def test_a_pending_claim_holds_the_opportunity_past_its_time(client, registration):
    """A run that dies once its loan application may exist: the opportunity stays held after its claim expires."""
    opportunity, _ = pended(client, registration)
    [marked] = [e for e in events(client, opportunity) if e["action"] == "registration_pending"]
    assert (marked["actor"], marked["detail"]) == ("registration", {})
    expire_claim(opportunity)
    for refused in (move(client, opportunity, "discarded", reason_code="not_interested"),
                    move(client, opportunity, "paused", reason_code="waiting"),
                    client.patch(f"/opportunities/{opportunity['id']}", json={"term_months": 24})):
        assert refused.status_code == 409
        assert refused.json()["detail"].startswith(PENDING)
    # What registration does not compare still changes
    assert client.patch(f"/opportunities/{opportunity['id']}", json={"email": "ana@example.com"}).status_code == 200
    assert opportunity_of(client, opportunity)["stage"] == "qualified"


def test_a_rerun_records_a_pending_registration_once_the_dead_runs_turn_ends(client, registration):
    opportunity, first = pended(client, registration)
    # While the first run's turn lasts, a rerun is refused, as any second run
    assert claim(client, opportunity, registration).status_code == 409
    expire_claim(opportunity)
    rerun = claim(client, opportunity, registration)
    assert rerun.status_code == 200, rerun.text
    assert rerun.json()["opportunity"]["registration_pending"] is True
    # The rerun found the loan in Fineract and records it, which ends the hold
    registered = registration_of(client, opportunity, headers=registration)
    assert registered.status_code == 200, registered.text
    assert (registered.json()["stage"], registered.json()["registration_pending"]) == ("registered", False)
    assert claims_of(opportunity) == []


def test_marking_pending_twice_changes_nothing(client, registration):
    opportunity, claimed = pended(client, registration)
    trail = events(client, opportunity)
    response = pend(client, opportunity, claimed["claim_id"], registration)
    assert (response.status_code, response.json()["registration_pending"]) == (200, True)
    assert events(client, opportunity) == trail


def test_a_claim_that_ended_is_not_marked_pending(client, registration):
    """The run's turn ended (expired, released or kept), or the claim is not this opportunity's: refused, so the
    run does not write its loan application."""
    opportunity = qualified_opportunity(client)
    other = qualified_opportunity(client)
    others = claim(client, other, registration).json()["claim_id"]
    expired = claim(client, opportunity, registration).json()["claim_id"]
    expire_claim(opportunity)
    released = claim(client, opportunity, registration).json()["claim_id"]
    assert release(client, opportunity, released, registration).status_code == 200
    kept = claim(client, opportunity, registration).json()["claim_id"]
    assert keep(client, opportunity, kept, registration, reason_code="error").status_code == 200
    trail = events(client, opportunity)
    for claim_id in (str(uuid.uuid4()), expired, released, kept, others):
        response = pend(client, opportunity, claim_id, registration)
        assert response.status_code == 409, (claim_id, response.text)
        assert response.json()["detail"].startswith(ENDED)
    assert events(client, opportunity) == trail
    assert opportunity_of(client, opportunity)["registration_pending"] is False
    assert opportunity_of(client, other)["registration_pending"] is False


def test_a_run_that_wrote_no_loan_releases_its_pending_claim(client, registration):
    """A run stopped after marking pending but before the loan application (needs_review): it releases its claim."""
    opportunity, claimed = pended(client, registration)
    response = release(client, opportunity, claimed["claim_id"], registration, reason_code="needs_review")
    assert response.status_code == 200, response.text
    assert (response.json()["registration_pending"], response.json()["registration_claimed_until"]) == (False, None)
    assert move(client, opportunity, "discarded", reason_code="not_interested").status_code == 200


def test_a_kept_pending_claim_still_holds_and_lets_a_rerun_claim_it(client, registration):
    opportunity, claimed = pended(client, registration)
    assert keep(client, opportunity, claimed["claim_id"], registration, reason_code="error").status_code == 200
    assert claims_of(opportunity) and opportunity_of(client, opportunity)["registration_pending"] is True
    assert move(client, opportunity, "discarded", reason_code="not_interested").status_code == 409
    rerun = claim(client, opportunity, registration).json()["claim_id"]
    # The rerun stops before it writes: the kept pending claim still holds the opportunity
    assert release(client, opportunity, rerun, registration, reason_code="needs_review").status_code == 200
    assert opportunity_of(client, opportunity)["registration_pending"] is True


def test_an_officer_reconciles_a_pending_registration(client, registration):
    """No loan application in Fineract: the officer ends the hold, and the opportunity may change again."""
    opportunity, _ = pended(client, registration)
    expire_claim(opportunity)
    response = reconcile(client, opportunity, headers={"X-Actor": "maria"})
    assert response.status_code == 200, response.text
    assert (response.json()["registration_pending"], response.json()["registration_claimed_until"]) == (False, None)
    assert claims_of(opportunity) == []
    [reconciled] = [e for e in events(client, opportunity) if e["action"] == "registration_reconciled"]
    assert (reconciled["actor"], reconciled["detail"]) == ("officer:maria", {"reason_code": "no_loan_in_fineract"})
    assert move(client, opportunity, "discarded", reason_code="not_interested").status_code == 200


def test_reconcile_waits_for_a_run_that_still_writes(client, registration):
    opportunity, claimed = pended(client, registration)
    trail = events(client, opportunity)
    response = reconcile(client, opportunity)
    assert response.status_code == 409
    until = datetime.datetime.fromisoformat(claimed["claimed_until"]).astimezone(datetime.timezone.utc)
    assert response.json()["detail"] == (f"a registration of this opportunity is under way, until {until:%H:%M:%S} UTC "
                                          "or until it finishes: reconcile it once it ends")
    assert (events(client, opportunity), opportunity_of(client, opportunity)["registration_pending"]) == (trail, True)
    # Kept (the run failed), it no longer writes: the officer may reconcile
    assert keep(client, opportunity, claimed["claim_id"], registration, reason_code="error").status_code == 200
    assert reconcile(client, opportunity, reason_code="loan_withdrawn").status_code == 200


def test_reconciling_with_nothing_pending_changes_nothing(client):
    opportunity = qualified_opportunity(client)
    trail = events(client, opportunity)
    response = reconcile(client, opportunity)
    assert (response.status_code, response.json()["registration_pending"]) == (200, False)
    assert events(client, opportunity) == trail


def test_reconcile_needs_a_reason(client, registration):
    opportunity, _ = pended(client, registration)
    expire_claim(opportunity)
    assert reconcile(client, opportunity, reason_code=None).status_code == 422
    assert reconcile(client, opportunity, reason_code="Not A Code").status_code == 422
    assert reconcile(client, opportunity, runs=None).status_code == 422
    assert reconcile(client, opportunity, runs=-1).status_code == 422
    assert opportunity_of(client, opportunity)["registration_pending"] is True


def test_only_an_officer_reconciles(client, registration, intake, eligibility, identity, assessment):
    """Not the registration workflow either: a person checks Fineract first. And an officer may not mark pending."""
    opportunity, claimed = pended(client, registration)
    expire_claim(opportunity)
    for headers in (registration, intake, eligibility, identity, assessment):
        response = reconcile(client, opportunity, headers=headers)
        assert response.status_code == 403, headers
        assert response.json()["detail"].endswith("may not reconcile a registration whose loan application may be in Fineract")
    assert pend(client, opportunity, claimed["claim_id"], None).status_code == 403
    assert opportunity_of(client, opportunity)["registration_pending"] is True


def test_each_registration_run_is_counted(client, registration):
    opportunity = qualified_opportunity(client)
    assert opportunity_of(client, opportunity)["registration_runs"] == 0
    first = claim(client, opportunity, registration).json()
    assert first["opportunity"]["registration_runs"] == 1
    # A run turned away (another runs) is not counted; one that comes once the other is released is
    assert claim(client, opportunity, registration).status_code == 409
    assert release(client, opportunity, first["claim_id"], registration).status_code == 200
    assert claim(client, opportunity, registration).json()["opportunity"]["registration_runs"] == 2


def test_a_reconcile_from_before_a_newer_run_is_refused_and_its_hold_survives(client, registration):
    """A's claim is pending and expired; the officer reads the opportunity and checks Fineract. Meanwhile run B
    claims it, marks pending, writes its loan application and fails to record it (kept). The officer's reconcile,
    from before B, is refused: B's loan application may be in Fineract."""
    opportunity, _ = pended(client, registration)
    expire_claim(opportunity)
    read = opportunity_of(client, opportunity)["registration_runs"]
    b = claim(client, opportunity, registration).json()["claim_id"]
    assert pend(client, opportunity, b, registration).status_code == 200
    assert keep(client, opportunity, b, registration, reason_code="error").status_code == 200
    held, trail = claims_of(opportunity), events(client, opportunity)
    response = reconcile(client, opportunity, runs=read)
    assert response.status_code == 409
    assert response.json()["detail"] == (f"a registration of this opportunity ran since it was read (registration_runs is "
                                          f"{read + 1}, not {read}): check Fineract again, then reconcile with "
                                          f"registration_runs={read + 1}")
    assert (claims_of(opportunity), events(client, opportunity)) == (held, trail)
    assert opportunity_of(client, opportunity)["registration_pending"] is True
    assert move(client, opportunity, "discarded", reason_code="not_interested").status_code == 409
    # Read again, and Fineract checked again: the reconcile goes through
    assert reconcile(client, opportunity, runs=read + 1).status_code == 200
    assert opportunity_of(client, opportunity)["registration_pending"] is False


def test_officers_find_the_pending_registrations(client, registration):
    pending, _ = pended(client, registration)
    other = qualified_opportunity(client)

    def found(**query):
        response = client.get("/opportunities", params=query)
        assert response.status_code == 200, response.text
        return [o["id"] for o in response.json()["opportunities"]]
    assert found(registration_pending="true") == [pending["id"]]
    assert found(registration_pending="false") == [other["id"]]
    assert set(found()) == {pending["id"], other["id"]}


def test_pending_is_added_to_a_database_made_before_it(client, registration):
    """An existing sandbox's claims and opportunities get `pending` when the LOS starts, as not pending, and its
    opportunities `registration_runs`, as 0."""
    opportunity = qualified_opportunity(client)
    assert claim(client, opportunity, registration).status_code == 200
    con = store.connect()
    try:
        con.run("ALTER TABLE opportunity_registration_claims DROP COLUMN pending")
        con.run("ALTER TABLE opportunities DROP COLUMN registration_pending")
        con.run("ALTER TABLE opportunities DROP COLUMN registration_runs")
        store.create_schema(con)
        pending = con.run("SELECT pending FROM opportunity_registration_claims WHERE opportunity_id = :id",
                          id=uuid.UUID(opportunity["id"]))
    finally:
        con.close()
    assert pending == [[False]]
    assert opportunity_of(client, opportunity)["registration_pending"] is False
    assert opportunity_of(client, opportunity)["registration_runs"] == 0
    assert claim(client, opportunity, registration).status_code == 409


# --- Assessments ----------------------------------------------------------------

BUREAU = {"provider": "simulated-bureau", "simulated": True, "score": 720, "delinquencies": 0}


def in_assessing(client, consent=True):
    opportunity = create(client, {**ANA, "national_id": "LOPA800101MDFRRN01"})
    if consent:
        client.post(f"/opportunities/{opportunity['id']}/consents/bureau")
    assert move(client, opportunity, "assessing").status_code == 200
    return opportunity


def assess(client, opportunity, recommendation="approve", reasons=(), headers=None, **fields):
    body = {"recommendation": recommendation, "reasons": list(reasons), "compared": read_for_registration(opportunity)}
    if recommendation != "consent_missing":
        body.update(bureau=BUREAU, rules={"recommendation": recommendation, "reasons": list(reasons)},
                    agent={"recommendation": recommendation, "source": "rules-fallback", "error": "no agent"})
    body.update(fields)
    return client.post(f"/opportunities/{opportunity['id']}/assessments", json=body, headers=headers)


LOW = [{"code": "bureau_score_low", "detail": "bureau score 520, below 550"},
       {"code": "high_amount", "detail": "amount 60000.00, above 50000"}]


def test_approve_and_refer_are_kept_and_leave_the_opportunity_in_assessing(client, assessment):
    opportunity = in_assessing(client)
    for recommendation in ("approve", "refer"):
        response = assess(client, opportunity, recommendation, headers=assessment)
        assert response.status_code == 200, response.text
        assert (response.json()["assessment"]["recommendation"], response.json()["opportunity"]["stage"]) == (recommendation, "assessing")
    listed = client.get(f"/opportunities/{opportunity['id']}/assessments").json()["assessments"]
    assert [a["recommendation"] for a in listed] == ["refer", "approve"]
    assert listed[0]["bureau"] == BUREAU and listed[0]["actor"] == "assessment"


def test_a_reject_pauses_the_opportunity_with_its_reasons(client, assessment):
    opportunity = in_assessing(client)
    after = assess(client, opportunity, "reject", LOW, headers=assessment).json()["opportunity"]
    assert (after["stage"], after["reason_code"]) == ("paused", "bureau_score_low")
    assert after["reason_note"] == "bureau score 520, below 550; amount 60000.00, above 50000"


def test_the_event_names_the_recommendation_and_codes_but_not_the_bureau(client, assessment):
    opportunity = in_assessing(client)
    assess(client, opportunity, "reject", LOW, headers=assessment)
    trail = events(client, opportunity)
    assessed = next(e for e in trail if e["action"] == "assessed")
    assert (assessed["actor"], assessed["detail"]["recommendation"], assessed["detail"]["reasons"]) == (
        "assessment", "reject", ["bureau_score_low", "high_amount"])
    # Exact details, not a search for the score's digits: ids could hold "520" by chance
    assert set(assessed["detail"]) == {"assessment_id", "recommendation", "reasons"}
    assert trail[-1]["detail"] == {"reason_code": "bureau_score_low"}
    assert "simulated-bureau" not in json.dumps(trail)


def test_consent_missing_is_recorded_without_a_bureau_result(client, assessment):
    opportunity = in_assessing(client, consent=False)
    reasons = [{"code": "consent_missing", "detail": "no bureau consent recorded"}]
    response = assess(client, opportunity, "consent_missing", reasons, headers=assessment)
    assert response.status_code == 200, response.text
    assert (response.json()["assessment"]["bureau"], response.json()["opportunity"]["stage"]) == (None, "assessing")


def test_consent_missing_is_refused_once_the_consent_is_recorded(client, assessment):
    opportunity = in_assessing(client, consent=False)
    client.post(f"/opportunities/{opportunity['id']}/consents/bureau")  # recorded while the assessment ran
    trail = events(client, opportunity)
    reasons = [{"code": "consent_missing", "detail": "no bureau consent recorded"}]
    response = assess(client, opportunity, "consent_missing", reasons, headers=assessment)
    assert response.status_code == 409
    assert "bureau consent is recorded now" in response.json()["detail"]
    assert client.get(f"/opportunities/{opportunity['id']}/assessments").json()["assessments"] == []
    assert events(client, opportunity) == trail


def test_consent_missing_sent_again_with_its_id_after_the_consent_changes_nothing(client, assessment):
    opportunity = in_assessing(client, consent=False)
    same = str(uuid.uuid4())
    reasons = [{"code": "consent_missing", "detail": "no bureau consent recorded"}]
    assert assess(client, opportunity, "consent_missing", reasons, headers=assessment, id=same).status_code == 200
    client.post(f"/opportunities/{opportunity['id']}/consents/bureau")
    trail = events(client, opportunity)
    assert assess(client, opportunity, "consent_missing", reasons, headers=assessment, id=same).status_code == 200
    assert len(client.get(f"/opportunities/{opportunity['id']}/assessments").json()["assessments"]) == 1
    assert events(client, opportunity) == trail


def test_a_bureau_based_assessment_without_consent_is_refused(client, assessment):
    opportunity = in_assessing(client, consent=False)
    response = assess(client, opportunity, "approve", headers=assessment)
    assert response.status_code == 409
    assert "bureau consent" in response.json()["detail"]
    assert client.get(f"/opportunities/{opportunity['id']}/assessments").json()["assessments"] == []


def test_an_assessment_is_refused_outside_assessing_or_after_a_change(client, assessment):
    opportunity = in_assessing(client)
    client.patch(f"/opportunities/{opportunity['id']}", json={"requested_amount": 16000})
    response = assess(client, opportunity, headers=assessment)
    assert (response.status_code, "requested_amount" in response.json()["detail"]) == (409, True)
    other = in_assessing(client)
    move(client, other, "pre_approved")
    assert assess(client, other, headers=assessment).status_code == 409
    assert client.get(f"/opportunities/{other['id']}/assessments").json()["assessments"] == []


def test_the_same_assessment_again_with_its_id_changes_nothing(client, assessment):
    opportunity = in_assessing(client)
    same = str(uuid.uuid4())
    first = assess(client, opportunity, "reject", LOW, headers=assessment, id=same)
    assert (first.status_code, first.json()["assessment"]["id"]) == (200, same)
    trail = events(client, opportunity)
    again = assess(client, opportunity, "reject", LOW, headers=assessment, id=same)
    assert (again.status_code, again.json()["opportunity"]["stage"]) == (200, "paused")
    assert events(client, opportunity) == trail


def test_an_id_already_recorded_with_true_sent_as_1_is_other_content(client, assessment):
    opportunity = in_assessing(client)
    same = str(uuid.uuid4())
    assert assess(client, opportunity, "approve", headers=assessment, id=same).status_code == 200
    other = assess(client, opportunity, "approve", headers=assessment, id=same, bureau={**BUREAU, "simulated": 1})
    assert other.status_code == 409


def test_an_id_already_recorded_with_other_content_is_refused(client, assessment):
    opportunity = in_assessing(client)
    same = str(uuid.uuid4())
    assert assess(client, opportunity, "approve", headers=assessment, id=same).status_code == 200
    other = assess(client, opportunity, "approve", headers=assessment, id=same, bureau={**BUREAU, "score": 740})
    assert other.status_code == 409
    assert len(client.get(f"/opportunities/{opportunity['id']}/assessments").json()["assessments"]) == 1


def test_a_new_assessment_with_the_same_recommendation_is_kept(client, assessment):
    opportunity = in_assessing(client)
    assert assess(client, opportunity, "approve", headers=assessment, id=str(uuid.uuid4())).status_code == 200
    assert assess(client, opportunity, "approve", headers=assessment, id=str(uuid.uuid4()),
                  bureau={**BUREAU, "score": 740}).status_code == 200
    listed = client.get(f"/opportunities/{opportunity['id']}/assessments").json()["assessments"]
    assert [a["bureau"]["score"] for a in listed] == [740, 720]


def test_a_new_assessment_from_a_stale_snapshot_is_refused(client, assessment):
    opportunity = in_assessing(client)
    assert assess(client, opportunity, "approve", headers=assessment, id=str(uuid.uuid4())).status_code == 200
    client.patch(f"/opportunities/{opportunity['id']}", json={"requested_amount": 16000})
    stale = assess(client, opportunity, "approve", headers=assessment, id=str(uuid.uuid4()))
    assert (stale.status_code, "requested_amount" in stale.json()["detail"]) == (409, True)


def test_the_size_limit_counts_letters_not_their_escapes(client, assessment):
    opportunity = in_assessing(client)
    agent = {"recommendation": "approve", "source": "agent-decision", "findings": "é" * 2000, "toolCalls": ["get_client_accts"]}
    assert assess(client, opportunity, "approve", headers=assessment, agent=agent).status_code == 200


@pytest.mark.parametrize("change", [
    {"recommendation": "maybe"},
    {"recommendation": "reject", "reasons": []},
    {"bureau": None},
    {"agent": {"findings": "x" * 2001}},
    {"bureau": {"blob": "x" * 2001}},
    {"compared": None},
    {"stage": "pre_approved"},
])
def test_an_assessment_is_validated(client, change):
    opportunity = in_assessing(client)
    assert assess(client, opportunity, **change).status_code == 422
    assert client.get(f"/opportunities/{opportunity['id']}/assessments").json()["assessments"] == []


def test_consent_missing_carries_no_bureau_result(client):
    opportunity = in_assessing(client, consent=False)
    assert assess(client, opportunity, "consent_missing", bureau=BUREAU).status_code == 422


def test_assessment_may_not_list_move_edit_consent_or_read_documents(client, assessment):
    opportunity = in_assessing(client)
    path = f"/opportunities/{opportunity['id']}"
    assert move(client, opportunity, "pre_approved", headers=assessment).status_code == 403
    for method, url, body in [
        ("GET", f"{path}/assessments", None),
        ("GET", "/opportunities", None),
        ("PATCH", path, {"email": "ana@example.com"}),
        ("POST", f"{path}/consents/sat", None),
        ("GET", f"{path}/documents", None),
        ("GET", f"{path}/events", None),
    ]:
        response = client.request(method, url, json=body, headers=assessment)
        assert response.status_code == 403, (method, url, response.text)
        assert response.json()["detail"].startswith("assessment may not ")
    assert opportunity_of(client, opportunity)["stage"] == "assessing"
