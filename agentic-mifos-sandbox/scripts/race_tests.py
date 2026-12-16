#!/usr/bin/env python3
# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
"""Race tests: the commercial flow under concurrent requests, on a running sandbox (README 4.13).

Each case makes two things happen at once that a working day can: two leads
for one person, an officer's edit or discard while a workflow runs, the same
request twice. Then it checks the outcome is safe: no duplicate left
unnoticed, no decision on data that changed since it was read, nothing in
Fineract that the LOS does not know of, and a clean answer for every caller.
Run from agentic-mifos-sandbox with the sandbox up, as for the demo's --fast
run (README 4.9):

    python3 scripts/race_tests.py                   every case, on OpenFn
    python3 scripts/race_tests.py --engine conductor
                                                    the same on Conductor OSS
    python3 scripts/race_tests.py --only intake-same-person,registration-vs-discard
    python3 scripts/race_tests.py --list            the cases and what each checks
    python3 scripts/race_tests.py --check-config    only check the configuration

A race shows only when two calls land in a short window, and where that window
falls differs by engine, machine and load. So a timed case does not assume how
long a run takes: it makes the officer's edit or discard 0.15 s after asking
for the run, doubling the delay until the workflow comes first, then tries
between the last delay where the officer came first and the first where the
workflow did, which is where the window is. It stops at the first attempt in
the window. A case whose attempts all fell outside its window proves nothing,
and says so. A simultaneous case runs in rounds.

It reaches the sandbox the demo's way (scripts/demo.py): the published ports
only, keys and tokens from .env as Compose resolves them, never printed, and
Fineract read only. No vision model or decision agent: the officer records the
identity check. Every run makes new fictitious applicants (CURPs starting with
PRUE, external IDs race-<run>-...), which stay until a reset (README 5).
Exit status: 0 when every case passed, 1 when one failed, 2 when none failed
but one never landed in its window (a timed case, or registration-twice's
staggered rounds).
"""

import argparse
import base64
import datetime
import random
import re
import string
import struct
import sys
import threading
import time
import zlib
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from functools import partial

# demo.py sits beside this script; importing it must not leave a __pycache__ in the checkout
sys.dont_write_bytecode = True
import demo

OFFICER = "race-tests"  # the officer's name in the LOS's audit trail
INTAKE_KEY, OFFICER_KEY = "OPENFN_INTAKE_API_KEY", "OPENFN_OFFICER_API_KEY"
LEADS = 4  # requests sent at once in an intake case
ROUNDS = 3  # rounds of a simultaneous case
OVER_LIMIT = 250000  # an amount above the sandbox loan product's 100,000
FIRST, LAST = 0.15, 40.0  # a timed case's first delay, doubled up to LAST until the workflow comes first
REFINE_ROUNDS, REFINE_POINTS = 2, 3  # then rounds of more delays where the outcomes turn
# Rounds of intake-same-person. OpenFn's worker starts simultaneous runs 0.05 to 1.1 s apart, and
# the race needs two leads within a few tens of milliseconds: rarely there (README 4.13).
SAME_PERSON_ROUNDS = {"conductor": 3, "openfn": 10}
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
SETTLE_SECONDS = 300  # how long to wait for a run that outlived the reply deadline to end
ENDED = ("COMPLETED", "FAILED", "TIMED_OUT", "TERMINATED")  # a Conductor workflow's final statuses
NOT_JUDGED = "no answer within the 30 s reply deadline, and the run's end cannot be established: not judged"


def placeholder_png() -> bytes:
    """A 1x1 white PNG for the identity document. Nothing reads the image here (the officer
    records the check), and the LOS checks only a document's first and last bytes."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\xff\xff")) + chunk(b"IEND", b""))


PLACEHOLDER = placeholder_png()


@dataclass
class Run:
    """A workflow run's answer. Both engines answer when the run has finished: 2xx with
    meta.state success, a failed state with its reason, or 504 after the 30 s reply deadline
    while the run goes on. Conductor's entry names the workflow in each; Lightning does not."""
    status: int
    state: str | None
    data: dict
    reason: str
    workflow_id: str | None = None

    @property
    def clean(self) -> bool:
        return 200 <= self.status < 300 and self.state == "success"

    def __str__(self) -> str:
        if self.status == 504:
            return "no answer within the 30 s reply deadline"
        if not self.clean:
            # Without the opportunity's id, so the same failure reads the same in a summary
            return f"run {self.state or self.status}" + (f" ({UUID.sub('<id>', self.reason)[:120]})" if self.reason else "")
        return str(self.data.get("decision") or self.data.get("outcome") or "success")


@dataclass
class Verdict:
    result: str  # PASS, FAIL or INCONCLUSIVE
    summary: str


def times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


def bad_replies(runs: list[Run]) -> str:
    bad = [str(run) for run in runs if not run.clean]
    return f"{len(bad)} of {len(runs)} replies not clean ({'; '.join(sorted(set(bad)))})" if bad else ""


class Races(demo.Demo):
    def __init__(self, config: dict):
        super().__init__(config, argparse.Namespace(pause=False, officer=OFFICER, fast=True))
        self.same_person_rounds = SAME_PERSON_ROUNDS[config["engine"]]
        self.made = 0

    # Applicants and runs
    def applicant(self, case: str) -> tuple[str, str, str]:
        """A new fictitious applicant: (CURP, external ID, phone)."""
        self.made += 1
        stamp = "".join(random.choices(string.digits, k=6)) + random.choice(string.digits + string.ascii_uppercase)
        return self.curp(1, stamp), f"race-{self.stamp}-{case}-{self.made}", self.phone()

    @staticmethod
    def lead(curp: str, external_id: str, phone: str) -> dict:
        return {"channel": "web", "external_id": external_id, "full_name": demo.NAME, "phone": phone, "national_id": curp,
                "requested_amount": 5000, "currency": "USD", "term_months": 12,
                "productive_use": "A second sewing machine for the workshop"}

    def workflow(self, name: str, body: dict, key: str = OFFICER_KEY) -> Run:
        status, answer = self.hook(name, body, key)
        meta = answer.get("meta") or {}
        return Run(status, meta.get("state") or answer.get("error"), answer.get("data") or {}, str(meta.get("reason") or ""),
                   meta.get("workflow_id"))

    def timed_after(self, barrier: threading.Barrier, name: str, body: dict) -> tuple[Run, float, float]:
        """timed_workflow, started at the same moment as the others waiting on `barrier`."""
        barrier.wait()
        return self.timed_workflow(name, body)

    def timed_workflow(self, name: str, body: dict) -> tuple[Run, float, float]:
        """A run, with when its request was sent and when it was answered (time.monotonic())."""
        sent = time.monotonic()
        return self.workflow(name, body), sent, time.monotonic()

    @staticmethod
    def together(calls: list) -> list:
        """Starts every call at the same moment, and returns their results in order."""
        barrier = threading.Barrier(len(calls))

        def go(call):
            barrier.wait()
            return call()
        with ThreadPoolExecutor(len(calls)) as pool:
            return list(pool.map(go, calls))

    def events(self, opportunity_id: str) -> list[dict]:
        return self.los_ok("GET", f"/opportunities/{opportunity_id}/events")["events"]

    def settle(self, runs: list[Run]) -> bool:
        """Whether every run has finished, so that what it left can be judged. A run answered once it
        had finished, unless it outlived the 30 s reply deadline (504) and went on. Conductor's entry
        names that workflow, whose status Conductor's read-only API gives: waited for, up to
        SETTLE_SECONDS. Lightning's 504 names no run, so its end cannot be established: False, and
        the caller reports the attempt as not judged (the 504 is an unclean reply either way)."""
        for run in runs:
            if run.status != 504:
                continue
            if not run.workflow_id:
                return False
            deadline = time.monotonic() + SETTLE_SECONDS
            while True:
                status, answer = demo.call("GET", f"{self.ui}/api/workflow/{run.workflow_id}?includeTasks=false")
                if status == 200 and answer.get("status") in ENDED:
                    break
                if time.monotonic() > deadline:
                    return False
                time.sleep(1)
        return True

    def fineract_find(self, path: str) -> dict | None:
        """GET from Fineract as the admin, read only; None when it has no such record."""
        token = base64.b64encode(f"{self.config['admin']}:{self.config['secrets']['FINERACT_ADMIN_PASSWORD']}".encode()).decode()
        status, answer = demo.call("GET", self.fineract_api + path,
                                   headers={"Authorization": "Basic " + token, "Fineract-Platform-TenantId": "default"})
        if status == 404:
            return None
        if status != 200:
            raise demo.Failed(f"Fineract answered {status} to GET {path.split('?')[0]}")
        return answer

    # Opportunities, prepared as the demo's --fast run does
    def qualifying(self, case: str) -> tuple[str, str, str]:
        """A complete lead through intake, moved to qualifying: (id, CURP, external ID)."""
        curp, external_id, phone = self.applicant(case)
        run = self.workflow("intake", self.lead(curp, external_id, phone), INTAKE_KEY)
        if run.data.get("outcome") != "complete":
            raise demo.Failed(f"preparing an opportunity: intake answered {run}")
        opportunity_id = run.data["opportunityId"]
        self.move(opportunity_id, "qualifying")
        return opportunity_id, curp, external_id

    def to_qualified(self, opportunity_id: str, curp: str) -> tuple[str, Run]:
        """Eligibility, the identity document checked valid by the officer, pre-approval and
        qualification: (the document's id, the eligibility run)."""
        run = self.workflow("eligibility", {"opportunity_id": opportunity_id})
        if run.data.get("decision") != "advance":
            raise demo.Failed(f"preparing an opportunity: eligibility answered {run}")
        document_id = self.los_ok("POST", f"/opportunities/{opportunity_id}/documents/curp", PLACEHOLDER, "image/png")["id"]
        self.record_check(opportunity_id, document_id, curp, "valid", [])
        self.move(opportunity_id, "pre_approved")
        self.move(opportunity_id, "qualified")
        return document_id, run

    def qualified(self, case: str) -> tuple[str, str, str, str]:
        """A qualified opportunity: (id, CURP, external ID, the identity document's id)."""
        opportunity_id, curp, external_id = self.qualifying(case)
        document_id, _ = self.to_qualified(opportunity_id, curp)
        return opportunity_id, curp, external_id, document_id

    def sweep(self, attempt) -> list[str]:
        """Finds the window without knowing how long a run takes on this engine, machine and load.
        attempt(delay) makes the officer's call `delay` seconds after asking for the run, and returns
        (kind, what it saw): "before" (the officer came first), "after" (the workflow did), "window"
        (in between: a failure, or a refusal once fixed) or "other". The delay doubles from FIRST until
        the workflow comes first; then, in REFINE_ROUNDS rounds, REFINE_POINTS more go between the
        latest "before" and the earliest "after", where the window lies. Stops at the first attempt in
        the window: one is evidence enough either way. Returns the kinds, in order."""
        seen = []

        def at(delay: float) -> str:
            kind, text = attempt(delay)
            seen.append((delay, kind))
            self.screen.line(f"at {delay:.2f} s: {text}")
            return kind
        delay = FIRST
        while at(delay) not in ("window", "after") and delay < LAST:
            delay = min(delay * 2, LAST)  # LAST is the last delay tried
        for _ in range(REFINE_ROUNDS):
            before = [d for d, kind in seen if kind == "before"]
            after = [d for d, kind in seen if kind == "after"]
            if "window" in (kind for _, kind in seen) or not after:
                break
            # Runs take longer or shorter from one to the next, so the two can overlap
            low, high = sorted((max(before) if before else 0.0, min(after)))
            self.screen.line(f"between {low:.2f} and {high:.2f} s, where the outcomes turn: {REFINE_POINTS} more")
            for i in range(REFINE_POINTS):
                if at(low + (high - low) * (i + 1) / (REFINE_POINTS + 1)) == "window":
                    break
        return [kind for _, kind in seen]

    # The cases --------------------------------------------------------------
    def intake_same_person(self) -> Verdict:
        rounds, missed, wrong, runs_all, gaps = self.same_person_rounds, 0, 0, [], []
        for r in range(1, rounds + 1):
            curp, external_id, phone = self.applicant("same-person")
            runs = self.together([partial(self.workflow, "intake", self.lead(curp, f"{external_id}-{n}", phone), INTAKE_KEY)
                                  for n in range(LEADS)])
            runs_all += runs
            if not self.settle(runs):
                self.screen.line(f"round {r}: {NOT_JUDGED}")
                continue
            found = self.los_ok("GET", f"/opportunities?national_id={curp}&limit=50")["opportunities"]
            left = sum(o["stage"] == "new" for o in found)
            set_aside = sum(o["stage"] == "paused" and o.get("reason_code") == "possible_duplicate" for o in found)
            # Every lead recorded: one kept new, each of the others paused as its possible duplicate
            right = len(found) == LEADS and left == 1 and set_aside == LEADS - 1
            missed += left > 1
            wrong += not right and left <= 1
            # How close the race came: the duplicate check of the second can miss the first only
            # when both search before either creates, a few tens of milliseconds
            created = sorted(datetime.datetime.fromisoformat(o["created_at"]).timestamp() for o in found)
            gaps.append((created[1] - created[0]) * 1000 if len(created) > 1 else 0)
            flag = ("" if right else " (DUPLICATE MISSED)" if left > 1
                    else f" (EXPECTED {LEADS}: ONE NEW, THE REST PAUSED AS possible_duplicate)")
            self.screen.line(f"round {r}: {len(found)} opportunities, the first two {gaps[-1]:.0f} ms apart, {left} left new, "
                             f"{set_aside} set aside{flag}; replies: {', '.join(map(str, runs))}")
        problems = [p for p in (f"{missed} of {rounds} rounds left more than one opportunity new" if missed else "",
                                (f"{wrong} of {rounds} rounds did not record {LEADS} leads, one new and the others paused as "
                                 "possible_duplicate") if wrong else "",
                                bad_replies(runs_all)) if p]
        if problems:
            return Verdict("FAIL", "; ".join(problems))
        return Verdict("PASS", f"{rounds} rounds: one opportunity left new each time, the others set aside "
                               f"(the first two leads reached the LOS {min(gaps):.0f} to {max(gaps):.0f} ms apart)")

    def intake_resent(self) -> Verdict:
        wrong, runs_all = 0, []
        for r in range(1, ROUNDS + 1):
            curp, external_id, phone = self.applicant("resent")
            lead = self.lead(curp, external_id, phone)
            runs = self.together([partial(self.workflow, "intake", lead, INTAKE_KEY) for _ in range(LEADS)])
            runs_all += runs
            if not self.settle(runs):
                self.screen.line(f"round {r}: {NOT_JUDGED}")
                continue
            found = self.los_ok("GET", f"/opportunities?external_id={external_id}&limit=50")["opportunities"]
            wrong += len(found) != 1
            self.screen.line(f"round {r}: {len(found)} opportunity; replies: {', '.join(map(str, runs))}")
        answers = [run for run in runs_all if run.clean and run.data.get("outcome") not in ("complete", "already_received")]
        problems = [p for p in (f"{wrong} of {ROUNDS} rounds made other than one opportunity" if wrong else "",
                                bad_replies(runs_all),
                                f"{len(answers)} replies neither complete nor already_received" if answers else "") if p]
        if problems:
            return Verdict("FAIL", "; ".join(problems))
        return Verdict("PASS", f"{ROUNDS} rounds: one opportunity each, every reply complete or already_received")

    def eligibility_vs_edit(self) -> Verdict:
        stale, refused, runs, other = 0, 0, [], []

        def attempt(delay: float) -> tuple[str, str]:
            nonlocal stale, refused
            opportunity_id, _, _ = self.qualifying("edit")
            with ThreadPoolExecutor(1) as pool:
                pending = pool.submit(self.workflow, "eligibility", {"opportunity_id": opportunity_id})
                time.sleep(delay)
                self.los_ok("PATCH", f"/opportunities/{opportunity_id}", {"requested_amount": OVER_LIMIT})
                run = pending.result()
            runs.append(run)
            if not self.settle([run]):
                return "other", NOT_JUDGED
            final = self.stage(opportunity_id)
            events = self.events(opportunity_id)
            edit = next(i for i, e in enumerate(events) if e["action"] == "updated")
            moved = next((i for i, e in enumerate(events) if e["actor"] == "eligibility" and e["action"] == "stage"), None)
            if moved is None and final["stage"] == "qualifying" and run.clean:
                refused += 1
                return "window", f"IN WINDOW, refused: nothing moved, eligibility answered {run}"
            if moved is not None and moved < edit:
                return "after", "the edit came once eligibility had moved it on"
            if final["stage"] == "paused" and final.get("reason_code") == "amount_out_of_range":
                return "before", "the edit came first: paused on the new amount"
            if final["stage"] == "documents":
                stale += 1
                return "window", "IN WINDOW: moved on to documents on the amount it read, not the edited one"
            other.append(final["stage"])
            return "other", f"unexpected: {final['stage']}, eligibility answered {run}"

        kinds = self.sweep(attempt)
        landed = f"the edit landed in the window {kinds.count('window')} of {len(kinds)} times"
        problems = [p for p in (f"eligibility moved it on despite the edit {times(stale)}" if stale else "", bad_replies(runs),
                                f"unexpected outcomes: {', '.join(other)}" if other else "") if p]
        if problems:
            return Verdict("FAIL", f"{landed}; " + "; ".join(problems))
        if not refused:
            return Verdict("INCONCLUSIVE", f"{landed}: between eligibility's read and its move")
        return Verdict("PASS", f"{landed}, refused each time")

    def eligibility_twice(self) -> Verdict:
        wrong, runs_all = 0, []
        for r in range(1, ROUNDS + 1):
            opportunity_id, _, _ = self.qualifying("twice")
            runs = self.together([partial(self.workflow, "eligibility", {"opportunity_id": opportunity_id}) for _ in range(2)])
            runs_all += runs
            if not self.settle(runs):
                self.screen.line(f"round {r}: {NOT_JUDGED}")
                continue
            moves = [e for e in self.events(opportunity_id) if e["actor"] == "eligibility" and e["action"] == "stage"]
            stage = self.stage(opportunity_id)["stage"]
            wrong += len(moves) != 1 or stage != "documents"
            self.screen.line(f"round {r}: {len(moves)} move, now {stage}; replies: {', '.join(map(str, runs))}")
        problems = [p for p in (f"{wrong} of {ROUNDS} rounds did not end with one move to documents" if wrong else "",
                                bad_replies(runs_all)) if p]
        if problems:
            return Verdict("FAIL", "; ".join(problems))
        return Verdict("PASS", f"{ROUNDS} rounds: one move each, both replies clean")

    def in_fineract(self, curp: str, external_id: str, document_id: str) -> dict:
        """What registration left in Fineract: the client by CURP, the loan application by the
        opportunity's external ID, the client's copies of the document, the loan's notes for Credit."""
        client = self.fineract_find(f"/clients/external-id/{curp}")
        loan = self.fineract_find(f"/loans/external-id/{external_id}")
        documents = self.fineract_find(f"/clients/{client['id']}/documents") or [] if client else []
        notes = self.fineract_find(f"/loans/{loan['id']}/notes") or [] if loan else []
        return {"client": client and client["id"], "loan": loan and loan["id"],
                "loan_status": loan and (loan.get("status") or {}).get("value"),
                "documents": sum(f"LOS document {document_id}" in str(d.get("description") or "") for d in documents),
                "notes": sum(str(n.get("note") or "").startswith(f"Registered from the LOS: opportunity {external_id}")
                             for n in notes)}

    def registration_twice(self) -> Verdict:
        wrong, runs_all, overlapped = 0, [], 0
        for staggered in (False, False, True, True):
            opportunity_id, curp, external_id, document_id = self.qualified("register-twice")
            body = {"opportunity_id": opportunity_id}
            if not staggered:
                when = "at once"
                runs = self.together([partial(self.workflow, "registration", body) for _ in range(2)])
            else:
                # The second once the first has created the client, while the first still writes the
                # document, the loan and the note: one run registers at a time, so the second must
                # write none of them twice (it answers in_progress). A round counts as staggered only
                # when the second was sent before the first answered: a run answers once it has
                # ended, so the two then overlapped.
                with ThreadPoolExecutor(2) as pool:
                    first, started = pool.submit(self.timed_workflow, "registration", body), time.monotonic()
                    while not first.done() and not self.fineract_find(f"/clients/external-id/{curp}"):
                        time.sleep(0.05)
                    second = pool.submit(self.timed_workflow, "registration", body)
                    (run1, _, first_answered), (run2, second_sent, _) = first.result(), second.result()
                runs = [run1, run2]
                running = second_sent < first_answered
                overlapped += running
                when = (f"the second once the first had created the client ({second_sent - started:.1f} s)"
                        if running else "the second after the first had answered: not a staggered race")
            runs_all += runs
            if not self.settle(runs):
                self.screen.line(f"{when}: {NOT_JUDGED}")
                continue
            stage = self.stage(opportunity_id)["stage"]
            found = self.in_fineract(curp, external_id, document_id)
            once = stage == "registered" and found["client"] and found["loan"] and found["documents"] == 1 and found["notes"] == 1
            wrong += not once
            self.screen.line(f"{when}: {stage}; in Fineract {'a' if found['client'] else 'no'} client, "
                             f"{'a' if found['loan'] else 'no'} loan application, {found['documents']} document, "
                             f"{found['notes']} note" + ("" if once else " (EXPECTED ONE OF EACH)")
                             + f"; replies: {', '.join(map(str, runs))}")
        problems = [p for p in (f"{wrong} of 4 rounds did not leave one registration (one client, loan, document and note)"
                                if wrong else "", bad_replies(runs_all)) if p]
        if problems:
            return Verdict("FAIL", "; ".join(problems))
        if not overlapped:
            return Verdict("INCONCLUSIVE", "at once, one of each in Fineract and both replies clean; but neither staggered "
                                           "round started the second while the first was still running")
        return Verdict("PASS", f"4 rounds (2 at once, {overlapped} of 2 with the second started once the first had created "
                               "the client): one of each in Fineract, both replies clean")

    def registration_vs_discard(self) -> Verdict:
        stranded, refused, runs, other = 0, 0, [], []

        def attempt(delay: float) -> tuple[str, str]:
            nonlocal stranded, refused
            opportunity_id, curp, external_id, document_id = self.qualified("discard")
            with ThreadPoolExecutor(1) as pool:
                pending = pool.submit(self.workflow, "registration", {"opportunity_id": opportunity_id})
                time.sleep(delay)
                status, _ = self.los_call("POST", f"/opportunities/{opportunity_id}/stage",
                                          {"stage": "discarded", "reason_code": "not_interested"})
                answered = time.time()
                run = pending.result()
            runs.append(run)
            if not self.settle([run]):
                return "other", NOT_JUDGED
            stage = self.stage(opportunity_id)["stage"]
            found = self.in_fineract(curp, external_id, document_id)
            registered = next((e for e in self.events(opportunity_id) if e["action"] == "registered"), None)
            # The discard was refused while registration held the opportunity: the LOS had answered the
            # discard before it recorded the registration (the LOS and this script share the host's
            # clock). A refusal answered after that came once the opportunity was registered.
            refused_while_running = (stage == "registered" and status == 409 and registered is not None
                                     and datetime.datetime.fromisoformat(registered["at"]).timestamp() > answered)
            if stage == "discarded" and (found["client"] or found["loan"]):
                stranded += 1
                left = (f"loan application {found['loan']} ({found['loan_status']})" if found["loan"]
                        else f"client {found['client']}")
                return "window", f"IN WINDOW: discarded in the LOS, but {left} left in Fineract"
            if stage == "discarded":
                return "before", f"the discard came first: registration answered {run}, nothing in Fineract"
            if refused_while_running:
                refused += 1
                return "window", "IN WINDOW, refused: the discard was refused while registration ran"
            if stage == "registered" and status == 409:
                return "after", "registration came first: the discard was refused once registered"
            other.append(stage)
            return "other", f"unexpected: {stage}, the discard answered {status}, registration answered {run}"

        kinds = self.sweep(attempt)
        landed = f"the discard landed in the window {kinds.count('window')} of {len(kinds)} times"
        problems = [p for p in (f"a client or loan application left in Fineract for a discarded opportunity {times(stranded)}"
                                if stranded else "", bad_replies(runs),
                                f"unexpected outcomes: {', '.join(other)}" if other else "") if p]
        if problems:
            return Verdict("FAIL", f"{landed}; " + "; ".join(problems))
        if not refused:
            return Verdict("INCONCLUSIVE", f"{landed}: while registration was writing to Fineract")
        return Verdict("PASS", f"{landed}, refused each time")

    def registration_twice_vs_discard(self) -> Verdict:
        """Two registrations at once, and the officer's discard as soon as the first answers. That one is
        usually the run turned away (in_progress) while the other still writes to Fineract: the discard
        must be refused until the other records the registration. The replies are registration-twice's
        to judge."""
        stranded, held, unjudged, other = 0, 0, 0, []
        for r in range(1, ROUNDS + 1):
            opportunity_id, curp, external_id, document_id = self.qualified("twice-discard")
            body, barrier = {"opportunity_id": opportunity_id}, threading.Barrier(2)
            with ThreadPoolExecutor(2) as pool:
                pending = [pool.submit(self.timed_after, barrier, "registration", body) for _ in range(2)]
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                first = next(iter(done)).result()[0]
                status, _ = self.los_call("POST", f"/opportunities/{opportunity_id}/stage",
                                          {"stage": "discarded", "reason_code": "not_interested"})
                answered = time.time()
                # Every reply, also one that came at the same moment as `first`
                runs = [future.result()[0] for future in pending]
            if not self.settle(runs):
                unjudged += 1
                self.screen.line(f"round {r}: {NOT_JUDGED}")
                continue
            stage = self.stage(opportunity_id)["stage"]
            found = self.in_fineract(curp, external_id, document_id)
            registered = next((e for e in self.events(opportunity_id) if e["action"] == "registered"), None)
            # Held by the other run: the first had ended (a 504 is a run still going) and the LOS refused the
            # discard before it recorded the registration (the LOS and this script share the host's clock);
            # refused after that, the opportunity was simply registered
            held_open = (first.status != 504 and stage == "registered" and status == 409 and registered is not None
                         and datetime.datetime.fromisoformat(registered["at"]).timestamp() > answered)
            if stage == "discarded" and (found["client"] or found["loan"]):
                stranded += 1
                seen = "IN WINDOW: discarded in the LOS, but " + (
                    f"loan application {found['loan']} ({found['loan_status']})" if found["loan"] else f"client {found['client']}"
                ) + " left in Fineract"
            elif held_open:
                held += 1
                seen = "IN WINDOW, refused: the first run had answered, the other still held the opportunity until it registered it"
            elif stage == "registered":
                seen = "refused once registered: the first to answer had registered it"
            elif stage == "discarded":
                seen = "the discard came first: nothing in Fineract"
            else:
                other.append(stage)
                seen = f"unexpected: {stage}, the discard answered {status}"
            self.screen.line(f"round {r}: the first answered {first}; {seen}")
        problems = [p for p in (f"a client or loan application left in Fineract for a discarded opportunity {times(stranded)}"
                                if stranded else "", f"unexpected outcomes: {', '.join(other)}" if other else "") if p]
        if problems:
            return Verdict("FAIL", "; ".join(problems))
        if unjudged:
            # A run still going may yet leave something in Fineract: those rounds prove nothing
            return Verdict("INCONCLUSIVE", f"{unjudged} of {ROUNDS} rounds not judged (a run whose end cannot be established)"
                                           + (f"; refused in {held}" if held else ""))
        if not held:
            return Verdict("INCONCLUSIVE", "no round discarded while one run had answered and the other still wrote")
        return Verdict("PASS", f"{held} of {ROUNDS} rounds discarded while the other run still wrote, refused each time")


# name: (what happens, what passes, the method)
CASES = {
    "intake-same-person": (f"{LEADS} leads for one person at once (the same CURP and phone)",
                           "one opportunity stays new, the others are set aside as possible duplicates; every reply clean",
                           Races.intake_same_person),
    "intake-resent": (f"one lead sent {LEADS} times at once (the same external ID)",
                      "one opportunity; every reply complete or already_received",
                      Races.intake_resent),
    "eligibility-vs-edit": ("the officer raises the amount above the product's limit while eligibility runs",
                            "eligibility never moves an opportunity on after an edit it did not check; every reply clean",
                            Races.eligibility_vs_edit),
    "eligibility-twice": ("eligibility asked twice at once",
                          "one move to documents; both replies clean",
                          Races.eligibility_twice),
    "registration-twice": ("registration asked twice: at once, and once the first has created the client in Fineract",
                           "one client, one loan application, one document and one note in Fineract; both replies clean",
                           Races.registration_twice),
    "registration-vs-discard": ("the officer discards the opportunity while registration runs",
                                ("never a client or loan application in Fineract for an opportunity the LOS discarded;"
                                 " every reply clean"),
                                Races.registration_vs_discard),
    "registration-twice-vs-discard": ("registration asked twice at once, and the officer discards once the first answers",
                                      ("refused while the other run still writes: never a client or loan application in "
                                       "Fineract for an opportunity the LOS discarded (the replies are registration-twice's)"),
                                      Races.registration_twice_vs_discard),
}


def case_names(value: str) -> list[str]:
    # Each case once, in the order given: a case run twice would keep only its last verdict
    names = list(dict.fromkeys(name.strip() for name in value.split(",") if name.strip()))
    unknown = [name for name in names if name not in CASES]
    if unknown or not names:
        raise argparse.ArgumentTypeError(f"unknown case {', '.join(unknown) or value!r}; the cases: {', '.join(CASES)}")
    return names


def main() -> int:
    parser = argparse.ArgumentParser(description="The commercial flow under concurrent requests, on a running sandbox (README 4.13).")
    parser.add_argument("--engine", choices=demo.ENGINES, default="openfn",
                        help="the workflow engine: openfn (Lightning's webhooks, the default) or conductor"
                             " (Conductor's entry; the conductor profile up as well)")
    parser.add_argument("--only", type=case_names, default=list(CASES), help="the cases to run, comma separated (default: all)")
    parser.add_argument("--list", action="store_true", help="list the cases and what each checks")
    parser.add_argument("--check-config", action="store_true", help="only check the configuration the tests need")
    args = parser.parse_args()
    if args.list:
        for name, (happens, passes, _) in CASES.items():
            print(f"{name}\n    {happens}\n    passes when: {passes}")
        return 0
    races = None
    try:
        config = demo.load_config(args.engine)
        engine = demo.ENGINES[args.engine]
        if args.check_config:
            print(f"engine: {engine['name']}")
            print("ports: " + ", ".join(f"{service} {port}" for service, port in config["ports"].items()))
            print(f"ways in: {engine['door']} for " + ", ".join(config["paths"]))
            print("keys and tokens, as Compose resolves them from .env: " + ", ".join(demo.SECRETS))
            print("configuration ok")
            return 0
        races = Races(config)
        demo.preflight(config, True, demo.running_services(args.engine))
        print(races.screen.bold(f"Race tests, run {races.stamp}: fictitious applicants {demo.NAME}"))
        print(f"Engine: {engine['name']}, through its {engine['door']} ({races.entry})")
        print(f"Officer: {OFFICER}; the identity checks recorded by the officer; Fineract only read.")
        verdicts = {}
        for i, name in enumerate(args.only, 1):
            happens, passes, method = CASES[name]
            races.screen.heading(f"[{i}/{len(args.only)}] {name}: {happens}")
            races.screen.line(f"passes when: {passes}")
            verdicts[name] = method(races)
            races.screen.line(races.screen.bold(f"{verdicts[name].result}: {verdicts[name].summary}"))
        races.screen.finish()
        print("\n" + races.screen.bold(f"Summary on {engine['name']}:"))
        for name, verdict in verdicts.items():
            print(f"  {name:<30} {verdict.result:<13} {verdict.summary}")
        results = {verdict.result for verdict in verdicts.values()}
        return 1 if "FAIL" in results else 2 if "INCONCLUSIVE" in results else 0
    except demo.Failed as failure:
        where = f" at {races.screen.current}" if races and races.screen.current else ""
        print(f"\nFAILED{where}: {failure}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted: the opportunities stay where they are in the LOS", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
