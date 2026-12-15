# Actions with approvals (Phase 6)

Maya types or says "I need 21 and 22 December off". The assistant shows a card with exactly what will be sent:
Annual Leave, 2 working days, 12 → 10. Only her yes sends it to Horilla, exactly once. Jordan, her manager, gets
his own card and approves it, and her balance goes from 12 to 10. **The model proposes, a person decides, our code
sends, Horilla checks and records.** Built 14 Dec 2026 (prompt 6.1).

Three actions and nothing else: ask for leave, cancel one's own request while it is waiting, approve or reject a
request of one's team. No other write exists in hr-assistant: no salary, no profile change, no generic HTTP, SQL or
URL tool.

> **Status: built; the automated checks and the live checks on the test copy ran on 14 Dec 2026.** Section 7 has the
> results and what they do not show.

## 1. Who decides what

| | Decides | Never decides |
|---|---|---|
| **Claude** | turns one sentence into a proposal through a tool: leave type (only if named), start date, end date, reason; or the start date of a request to cancel. Asks one short question if the dates are unclear | whose leave it is, whether it is allowed, the number of days, the balance, whether anything is sent. It has no tool that writes, approves or rejects |
| **Our code** (`app/actions`) | whether a message asks to act (`rules.wants_action`); whether a short answer is a yes (`rules.answer_word`); that the dates are real, in the future and within a year; the leave type exists for this employee; the working days (Monday to Friday); that the balance is enough and no request overlaps; the card, its hash and its expiry; that a yes wins exactly one database update; that nobody gets a card for their own request | what Horilla allows: every write goes to Horilla's own API with the user's own token |
| **Horilla** | who may create, withdraw, approve or reject; it refuses a manager approving their own request, a non-manager approving, overlapping dates and a short balance; it counts the days it stores | |
| **The person** | yes or no on a card with the exact details; a manager approves or rejects | |

The identity is always the verified login (`/api/v1/mobile/home/` for the forwarded 5-minute token). A proposal that
names a person (`employee_id`, `on_behalf_of` and the rest of `IDENTITY_KEYS`) is refused before anything is checked.

## 2. The graph

```mermaid
flowchart LR
  start([message]) --> understand["understand<br/>Claude proposes, through a tool"]
  understand -->|unclear, refused| ended([one short question])
  understand --> check["check<br/>our code: dates, type, days,<br/>balance, overlap; the card"]
  check -->|not possible| ended
  check --> confirm{{"confirm<br/>PAUSE: interrupt()<br/>the person's yes or no"}}
  confirm -->|expired| check
  confirm -->|no, superseded| record
  confirm -->|"yes (won the claim)"| send["send<br/>check again with the user's token,<br/>write once, with the request key"]
  send -->|a request| wait{{"wait_for_manager<br/>PAUSE: interrupt()<br/>approved, rejected, withdrawn"}}
  send -->|a cancel or a decision| record["record"]
  wait --> record
  record --> done([end])
```

One graph, three kinds of thread: `request` (Maya asks), `cancel` (Maya withdraws a waiting request), `decide`
(Jordan's card for one request of his team). A thread is one action. A pause is LangGraph's `interrupt()`; an answer
comes back as `Command(resume=...)`. The Postgres checkpointer (`langgraph-checkpoint-postgres`, pinned) saves the
state after every step in `ai_assistant_db`, never in Horilla's database, so a restart of the assistant loses
nothing. When Jordan approves, his `decide` thread ends and resumes Maya's `request` thread at `wait_for_manager`.
Requests decided in Horilla's own pages are noticed the next time Maya's panel opens.

**A node runs again from its start when it is resumed.** So:

- no node does anything before its pause (`confirm` and `wait_for_manager` start with `interrupt()`);
- every audit row carries a fixed event key (`thread:step:card`), so a step that runs twice is written once;
- a status only moves forward through a conditional `UPDATE ... WHERE status = ...`;
- `send` first looks in Horilla for a request carrying its own request key, and only writes if there is none.

**Kept out of the state, and so out of the checkpoints:** the token, the message text and the HTTP client. They
travel in the run's context (`Runtime.context`), which LangGraph never saves. A test greps the checkpoint tables
and the audit for the token and the message (`test_7_the_audit_holds_ids_and_hashes_never_words_or_tokens`).

Questions keep their Phase 1 to 5 path; LangGraph is used only for actions. Without Claude the actions are not
offered: an action sentence gets the old read-only reply, and the panel shows no cards.

## 3. The Horilla endpoints, and how each was verified

Every call is in `app/actions/horilla_leave.py`, with a fixed path and the token of the person acting.

| Call | Used for | Verified on 14 Dec 2026 |
|---|---|---|
| `GET /api/v1/mobile/home/` | who is acting, before every write | already in use since Phase 1 |
| `GET /api/v1/leave/available-leave/` | leave types and balance of the user | Maya: Annual Leave (id 8) 12, Sick Leave (9) 10 |
| `GET /api/v1/leave/user-request/` and `.../<id>/` | the user's own requests; the detail has the description with the request key | the list leaves the description out, the detail has it; another person's id gives 400 |
| `GET /api/v1/leave/request/` | a manager's team requests (`status == requested` filtered in our code) | Jordan: Maya's requests; Ravi: 403; Maya: 403 |
| `POST /api/v1/leave/user-request/` | ask for leave | 201, `requested_days` 2 for 21 to 22 Dec; the same dates again: 400 "already a leave request"; 28 days: 400 "not enough"; **a past date: 201** (no past-date rule configured), so our code refuses past dates |
| `DELETE /api/v1/leave/user-request/<id>/` | withdraw one's own waiting request | Maya, waiting: 200; Maya, approved: 400 "Access Denied"; Ravi, Maya's: 400; again: 400 |
| `PUT /api/v1/leave/approve/<id>/` | the manager approves | Maya her own: 403 "You cannot approve or reject your own request"; Ravi: 403; Jordan: 200 and Maya 12 → 10; again: 400 "Nothing to approve" |
| `PUT /api/v1/leave/reject/<id>/` | the manager rejects | Jordan: 200, balance unchanged; again: 400 "Nothing to reject" |

How: the writes were made as Maya, Jordan and Ravi through Horilla's own API (Django test client with real JWTs)
inside one database transaction that was **rolled back**, so the normal stack's data was not changed. Then the whole
flow ran live through the public door on the test copy (section 7).

**Withdrawing is a DELETE.** Horilla has no other way to withdraw a waiting request (`PUT /cancel/<id>/` is only for
approved leave). It is the only delete in hr-assistant: one fixed path, the user's own token, only after a card and a
yes, only while the request is still waiting (checked again just before), and Horilla refuses anything else. The
audit keeps the request id, dates and type of what was withdrawn.

**Working days.** Holidays and company leave are 403 for employees and managers, so our code counts Monday to
Friday. After sending, Horilla's own `requested_days` is compared with the card; if they differ (a public holiday),
the audit gets `days_differ` and the user is told the number Horilla counted.

## 4. The new tables (migration 0004, `ai_assistant_db` only)

**`action_request`**: one row per thread. `thread_id`, `kind`, `actor_employee_id` (from the login),
`horilla_request_id`, `args` (exactly what will be sent), `args_hash`, `card_id`, `card`, `card_expires_at`,
`status` (open, confirmed, sending, waiting, done, declined, superseded, failed), `request_key` (unique),
`lease_until`. A partial unique index allows one live manager card per request and manager.

**`action_audit`**: append-only. `at`, `thread_id`, `kind`, `actor_employee_id`, `step`, `answer` (yes, no, approve,
reject), `args_hash`, `card_id`, `card`, `horilla_status`, `horilla_request_id`, `detail` (a short code), and a
unique `event_key`. No message text and no tokens. A trigger refuses UPDATE, DELETE and TRUNCATE for every role,
the owner included; the retention cleanup does not touch it.

**LangGraph's checkpoint tables** (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`),
created by the pinned saver's own `setup()` inside the migration, on a separate autocommit connection because it
builds its indexes concurrently. The checkpointer pool has 2 connections (the app has 5; the role allows 10).

## 5. Exactly once, and a yes bound to the details

1. The card stores the SHA-256 of `{kind, actor, args}`. The panel sends back the card id and the hash with the yes.
2. A yes counts only if it wins one statement: `UPDATE action_request SET status = 'confirmed' WHERE thread_id = ...
   AND status = 'open' AND card_id = ... AND args_hash = ... AND card_expires_at > now()`. A second click, another
   tab or a retry loses it.
3. One run of a thread at a time, across processes: a lease (`lease_until`, 30 s) taken before the graph runs.
4. Before writing, `send` checks again with the user's own token: still the same person, still enough balance,
   still no overlapping request; for a manager, the request is still waiting with the same details.
5. Every request carries its request key in the description. If Horilla's answer is lost, the next Confirm finds the
   request by its key instead of writing a second one (`found_after_retry`). Horilla's own overlap rule is the
   last guard.

A typed or spoken yes counts only while exactly one card it can answer is open. "approve" with two manager cards
open asks which one. Anything longer than an answer ("yes and approve all the others") is not a yes.

## 6. Demo guide (about 5 minutes)

1. As Maya (`maya@northwind.example`), open the AI panel and type **I need 21 and 22 December off**. The card shows
   Annual Leave, Mon 21 Dec 2026 to Tue 22 Dec 2026, 2 working days, balance **12 → 10**. In Horilla's Leave page:
   nothing yet.
2. Click **Confirm**. "Sent." The request is in Horilla, waiting. Click Confirm again: "That card was already used."
3. Type **approve**: nothing happens to it, Maya has no manager card. Horilla would refuse it as well.
4. As Jordan, open the panel: one card, Maya Collins, 2 days. Click **Approve**.
5. As Maya, ask **How many annual leave days do I have left?**: **10**.
6. As Ravi, the panel shows no card. As Maya, type **I need 23 December off** and click **Confirm**, then type
   **Cancel my leave request for 23 December** and say **yes**: the request is gone, the balance unchanged.
7. In `ai_assistant_db`: `select step, answer from action_audit order by id;` shows every step.

## 7. Results (14 Dec 2026)

See [TEST_REPORT_ACTIONS.md](TEST_REPORT_ACTIONS.md) for the eight checks, the suites run again and the
evaluator scorecard.

## 8. ADR-009: LangGraph and a database claim for actions, only for actions

**Context.** An action pauses twice for people, possibly for days, and must survive a restart. A yes must apply to
exactly the details shown, once.

**Decision.** LangGraph runs the action flow (interrupt and resume, a Postgres checkpointer in `ai_assistant_db`).
Exactly-once and the binding of a yes are not left to the graph: a conditional UPDATE in our own table decides who
wins a yes, a lease keeps one run per thread, and the request key makes a repeated send find the first one.
Questions keep their own small loop (Phases 1 to 5).

**Why not more of LangGraph.** A graph for questions would replace a loop that is tested and measured for no gain.
LangGraph's checkpoints alone cannot stop two processes resuming the same interrupt at the same moment.

**Consequences.** Two new dependencies (`langgraph`, `langgraph-checkpoint-postgres`, both pinned) and their four
tables. No tracing (`LANGSMITH_TRACING=false`): logs hold ids, steps and timings only.

## 9. Limitations

- **Public holidays** are not visible to employees in Horilla's API, so a card counts Monday to Friday. When Horilla
  counts fewer days the user is told after sending, not before.
- **Only Annual and Sick Leave of the user's own company**, full days. No half days, no attachments (a type that
  requires one is refused by Horilla).
- **An approved leave cannot be cancelled here**: that needs a manager's decision in Horilla.
- **Dates are read in UTC.** Just after midnight in London, "tomorrow" may be read one day early; the card shows the
  dates, so the person sees it before saying yes.
- **Manager cards** come from Horilla's list when the panel opens: at most 10, and a manager in a multi-approval
  chain sees them only if Horilla lists them to him.
- **"For someone else" is never possible, but not refused in words**: "book leave for Maya" said by Jordan becomes,
  at most, a card for Jordan's own leave ("Who: Jordan Lee"), which he can cancel. No tool can name a person.
- **Only clear words are a yes**: "yes", "confirm", "go ahead", "send it", "do it" (also after "ok"). A bare "ok" is
  not, so a word said to something else cannot send a request.
- **A reject that Horilla answers with an error 500** (for example a manager who has no balance of that leave type,
  because of the bug below) is shown as "Horilla did not confirm, click again"; nothing is ever sent twice, but the
  manager is not told why.
- **Checkpoints are not cleaned up yet.** Finished threads stay in the checkpoint tables; they hold no tokens and no
  message text, but they grow.
- **A Horilla bug found on the way**, not fixed here (Horilla's core is not changed in this phase): rejecting a request
  saves the *rejecting manager's* balance row instead of the employee's (`LeaveRequestRejectAPIView.leave_calculation`
  uses `request.user.employee_get`). For a waiting request it adds 0 days, so nothing visible changes; for an approved
  one it would credit the days to the manager. The assistant only rejects waiting requests.
