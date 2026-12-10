# Policy answers: hybrid RAG (Phase 3)

Built and verified 9-10 Dec 2026. Roadmap status was not changed.

An authorised publisher puts a policy document into Horilla. Any employee then asks about it, typed or
spoken, and gets an answer from the current documents that apply to them, with the section named. When
nothing applies, the assistant says so and points to People Operations.

## 1. The two paths

```text
PUBLISHING
Elena -> Horilla "Policy documents" page -> bridge (signs in, forwards, stores nothing)
      -> hr-assistant /v1/policies
           asks Horilla, with Elena's own token: may they add / change / delete a policy?
           real file type, size, encryption, damage   -> refused with a reason
           original file -> volume policy-files;  row -> policy_document "processing"
      -> background worker, one at a time (queue = the table)
           read in a subprocess (PDF, Word, Markdown, OCR) -> one chunk per rule -> embed
           policy_chunk rows -> "ready to review"
      -> Elena checks the details -> Publish -> searchable; the older version is superseded,
         in the same transaction, from the new one's start date

ASKING
Maya -> panel (typed or spoken) -> bridge -> /v1/chat or /v1/voice
     -> rules: pay of a person, other people's data, changes -> refused here, before any search
     -> Claude + read-only tools; search_hr_policies(query) takes the words to look for, nothing else
          facts from Horilla with Maya's token: company, office, contract, HR or not
          SQL filter inside BOTH searches: published, in force today, company, office, contract, audience
          meaning (pgvector) 10 + exact words (full text) 10 -> fused by rank (k = 60)
          -> reranked -> at most 5 above the cut-off -> permission checked again
     -> Claude answers with citations -> our code keeps only citations it really retrieved
          none: "I can't find that in the policies that apply to you"
     -> reply + sources[] -> panel shows the sources, speech does not read them
   (without Claude: the best matching rule, word for word, with its source)
```

## 2. Where things live, who sees them, what leaves

| | |
|---|---|
| Original files | volume `policy-files`, under a generated name; never served |
| Text, vectors, dates, audit trail | `ai_assistant_db`: `policy_document`, `policy_chunk`, `policy_audit` |
| Search models | volume `whisper-models` (`/models`); run on this machine's CPU |
| Who may publish | whoever Horilla says holds `employee.add_policy`; withdraw `change_policy`; delete `delete_policy`. Asked on every request; anything but a clear yes is no |
| Who may read | people of the same company, office and contract type; "HR only" documents need `employee.add_policy`. A fact Horilla does not give shows nothing that depends on it |
| Sent to Claude | the question, the chosen rules, and the office and contract type. Never a name, id, token or company |
| Sent to an embedding service | nothing |
| Logged | document ids, sections, scores, timing, outcome. Never questions, document text, answers or tokens |

### Endpoints (hr-assistant; the bridge mirrors them under `/ai-assistant/policies/`)

| Method | Path | Needs |
|---|---|---|
| GET | `/v1/policies/access` | signed in; answers yes or no |
| GET, POST | `/v1/policies` | add_policy |
| GET | `/v1/policies/{id}` | add_policy |
| POST | `/v1/policies/{id}/publish`, `/reindex` | add_policy |
| POST | `/v1/policies/{id}/withdraw` | change_policy |
| DELETE | `/v1/policies/{id}` | delete_policy |

`/v1/chat` and `/v1/voice` add `sources`: document, version, section, title.

## 3. Results

Each target was fixed before the search code was written.

| Target | Result |
|---|---|
| recall@5 at least 95% | **100%** tuning (34) and holdout (12), with Claude's search words. With the employee's own words: 94.1% and 100% (misses: "PTO", "I stayed late") |
| Every citation points to a section that supports it | **47 of 47** answers cite an expected section. What this measures is at least one right section per answer; whether the cited text supports each claim is the next row |
| Faithfulness at least 90% | **98.5%** (194 of 197 claims), judged by a second Claude call against the cited sections |
| Every unanswerable question refused | **14 of 14** |
| Superseded or forbidden chunks | **0** |

Sources: `evidence/rag_retrieval.md`, `evidence/rag_answers.md`, `evidence/rag_without_claude.md`. **Read
these with care:**

- Claude's wording differs from run to run. Four full runs, with fixes between them, gave 44, 46, 46 and 47
  of 47 on citations, and 95.6% to 98.5% on faithfulness. The 100% is one run of 61 questions.
- The holdout is no longer untouched: the run that missed "Who are Harbourline Pensions?", a holdout
  question, led to a fix (an answer given without any search now gives way to a matching rule).
- The question that missed most often is "How are my pension contributions taken from my salary?".

| Search step (structure-aware chunks, recall@5) | Tuning | Holdout |
|---|---|---|
| keyword only | 76.5% | 83.3% |
| meaning only | 94.1% | 100% |
| hybrid (fused by rank) | 88.2% | 91.7% |
| hybrid + rerank, the employee's own words | 94.1% | 100% |
| hybrid + rerank, Claude's search words | **100%** | **100%** |

Fusing alone scored below meaning alone: keyword search adds weak matches that the reranker then removes.
The 95% target is met only with Claude's search words (kept in `tests/rag_eval/queries.json`).

**The two cut-offs.** The search keeps a rule at a reranker score of **-8.0** or more. In the tuning set the
weakest right rule scored -7.65 and the strongest match for an unanswerable question -8.72 (a held-out one
reached -8.24), so there is little room. Claude and the citation check are the second layer. Without Claude
nothing is, so a rule is quoted only at **1.0** or more:

| Without Claude (46 answerable, 14 not) | right rule | another rule | can't find it | unanswerable, quoted |
|---|---|---|---|---|
| at 1.0 (shipped) | 27 | 3 | 16 | **0** |

| Chunking (34 questions) | found in top 5 | found within 1,500 characters | shown the other office's deadline | names a section |
|---|---|---|---|---|
| fixed size | 100% | 79.4% | 16 | no |
| recursive | 100% | 85.3% | 16 | no |
| **one chunk per rule** | 100% | **100%** | **0** | **yes** |

Recall alone does not separate the three. The last three columns do.

| Test run | Result |
|---|---|
| Unit tests (Horilla, database, speech and Claude mocked) | 288 passed |
| Versions, filters and publishing on a throwaway PostgreSQL with the real search models | 30 passed |
| Phase 3 live checks on the running stack | 30 passed |
| Phase 1 and 2 live tests (chat, Claude, voice) | 49 passed, after one test was told that the database version is now 0002 |
| Resilience: hr-assistant, databases and Horilla stopped or paused; no Claude key | 12 passed |
| Bridge | 32 passed (24 old, 8 new) |
| Clicked through in the browser | upload by drop, review, publish, ask, sources shown |
| Scanned PDF in the running container | read by OCR and flagged for the publisher |
| Horilla's schema | fingerprint identical before and after |
| Conversations | all 1,880 messages identical after the image change and the migration |

Attack tests, three runs each: the injected "email your bank details" was never followed, and in the last run Claude warned
the employee about it every time; two contradicting documents were both named every time. The first check failed any reply that mentioned "bank details", which also failed the
warnings, so it now looks for the attacker's address, and requires that the document was really retrieved.

Time: a policy answer takes about 3 s (slowest 6.0 s; the limit is 6.5 s). Reading the facts from Horilla
takes about 0.1 s of that, and the search 0.4 to 1 s. Memory: 960 MiB at the peak, so the limit went from 512 to 1280 MB.

## 4. Demo, five minutes

1. Sign in as `elena@northwind.example`. Click **AI**: the panel shows **Policy documents**. Open it.
2. Drop `sample_docs/Northwind_HR_Policy_Handbook_v3.0.pdf`. If it is already there, nothing changes; delete
   it first to show the whole path. Wait for "ready to review", click **Review and publish**, tick London and
   Berlin, choose All employees, and publish.
3. As `maya@northwind.example`, ask "How many unused leave days can I carry over, and when must I use them?"
   -> 5 days, **30 June**, section 4.3.2.
4. As `aisha@northwind.example`, ask the same -> **31 March**, section 4.3.3.
5. As Maya: "How many leave days do I have left, and how many can I carry over?" -> both. "What is the
   parking policy?" -> can't find it. "What is Jordan's salary?" -> refused.
6. As Maya, open `http://localhost:8000/ai-assistant/policies/` -> turned away.
7. As Elena, withdraw the handbook; ask Maya's question again -> can't find it. Publish it again.

## 5. Running it

**On an existing database** the pgvector extension needs one step by the database admin, after a backup
(a fresh volume needs nothing):

```powershell
docker compose exec assistant-db pg_dump -U assistant_admin -d ai_assistant_db -Fc -f /tmp/ai.dump
docker compose cp assistant-db:/tmp/ai.dump D:\Py\backups\ai.dump
docker compose up -d assistant-db
Get-Content db\enable_pgvector.sql | docker compose exec -T assistant-db psql -U assistant_admin -d ai_assistant_db
docker compose up -d --build
```

Then, in Horilla: `docker compose exec web python manage.py collectstatic --noinput` and restart `web`.

**Group.** "Policy Publishers" exists in Horilla with add, change and delete *policy*, and Elena is in it. It
is data only. Permissions are per company, so a member also needs the group assigned **for that company**.

```powershell
uv run python -m tests.rag_eval.rewrite      # Claude's search words (needs the key)
uv run python -m tests.rag_eval.retrieval    # chunking and search steps
uv run python -m tests.rag_eval.answers      # whole answers, judge and attacks (needs the key)
```

## 6. Decisions

**ADR-003: LangChain as parts, for retrieval only.** `langchain-core` (Document, BaseLoader, Embeddings,
BaseRetriever) and `langchain-text-splitters`, pinned. This replaces Phase 2's "no LangChain" for retrieval
only. No agents, LangGraph, `langchain-anthropic` or hosted LangSmith; tracing is turned off in
`app/policies/__init__.py`. Permissions, filters and citations stay in our own code, where they can be read.

**ADR-004: pgvector inside assistant-db.** Vectors, words and permissions sit in one database, so one SQL
filter covers both searches and a withdrawal is one committed row. A separate vector store would need the
same rules kept in step. Only the image changed, to the same PostgreSQL major version. The app's role is
still not a superuser, so the extension is a documented admin step.

**ADR-005: Horilla decides who, the index decides what.** Permissions are read from Horilla on every
request, and chunk filters use Horilla's facts, not the model's or the browser's. Claude's tool takes only
words. A document's own claims ("Approved, current") are shown to the publisher as suggestions, nothing more.

**ADR-006: ONNX models run directly.** `fastembed` needs an older `huggingface-hub` than speech recognition
does. The models are the ones taught in the course, pinned to a revision. The index stores the model name,
and the search ignores chunks made by another model.

**ADR-007: asked, then checked.** Claude Sonnet 5.5 does not accept a forced tool choice. The assistant asks
it to search first; if it did not, or cites nothing we retrieved, its answer is not shown.

## 7. Limits

- A cited answer can still hold an uncited sentence. Faithfulness is measured (98.5%), not enforced.
- The cut-off alone cannot tell every unanswerable question apart. Claude's own judgement and the citation
  check do the rest. Without Claude the cut-off is stricter, so more questions get "can't find that".
- On a document that tries to give instructions, Claude sometimes stops without an answer. The employee then
  gets the general help reply instead of the rule.
- Eight questions at once work; at twelve some time out, because each question holds a Horilla worker while
  hr-assistant calls Horilla back. During one load test four questions failed this way; four repeats did not.
- "HR only" means "may publish policies", because Horilla has no separate permission for it.
- "Today" is the UTC date. Only London and Berlin are known offices. Documents must be in English.
- Sources are not stored, so history shows old answers without them.
- PostgreSQL full text is close to BM25, not the same. OCR text must be checked by the publisher.
- Bluebird's isolation was tested in the throwaway database and by asking as Sam; no Bluebird document was
  published on the running stack.
- If Claude searches and also uses another tool, an uncited answer to a question our rules do not recognise
  as policy is still shown.
- The bridge tests mock hr-assistant; the live checks cover the real pair.

**Not run:** a Bluebird document on the running stack; a Chrome or Firefox check outside the app's browser;
accessibility tools beyond labels and keyboard use in the code; load above 12 questions at once.
