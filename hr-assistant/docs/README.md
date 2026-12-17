# hr-assistant docs

Stage 1-4 deliverables (5 Dec 2026), updated with the approved decisions (6 Dec 2026).

> **Approved 6 Dec 2026:** Option B (keep the lightweight Django bridge) · **assistant database on its own PostgreSQL container** (ADR-002, 6 Dec; replaces the first decision, a second database on Horilla's instance) · Horilla's Postgres holds nothing of the assistant · no salary or payroll in Phase 1 · holiday API restriction respected.


| File | What it answers |
|---|---|
| [ROOT_CAUSE_ANALYSIS.md](ROOT_CAUSE_ANALYSIS.md) | what is actually broken today, with evidence |
| [ARCHITECTURE.md](ARCHITECTURE.md) | the shape: system, components, lifecycle, networking, failure isolation |
| [AUTHENTICATION_FLOW.md](AUTHENTICATION_FLOW.md) | who may see what; **Option A vs Option B** |
| [DATABASE_DESIGN.md](DATABASE_DESIGN.md) | ADR-002 (own PostgreSQL container), ADR-001 (superseded), roles, tables, pooling, backups |
| [API_INVENTORY.md](API_INVENTORY.md) | every FastAPI endpoint, existing and proposed |
| [HORILLA_API_MAPPING.md](HORILLA_API_MAPPING.md) | every Horilla endpoint used, verified per role |
| [TEST_PLAN.md](TEST_PLAN.md) | unit, integration, DB, security, resilience, E2E (plan; results in TEST_REPORT.md) |
| [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) | decisions needed, then Stages 5-12 file by file |
| [TEST_REPORT.md](TEST_REPORT.md) | actual results of every test run, Git baseline comparison |
| [VOICE_AND_CLAUDE.md](VOICE_AND_CLAUDE.md) | voice input and spoken replies (Phase 1), Claude tool calling (Phase 2): data flow, audio lifetime, tools, evaluation, demo, limits |
| [RAG.md](RAG.md) | policy documents and hybrid RAG (Phase 3): both paths, privacy, results, demo, ADR-003 to 007, limits |
| [MEMORY.md](MEMORY.md) | conversation memory (Phase 4): what is stored, sent and deleted, token budget, checks, demo, ADR-008, limits |
| [MCP.md](MCP.md) | the Horilla MCP server (Phase 7): one tool layer, the tools and their schemas, one call from Claude to Horilla, sign-in, limits, audit; request_leave and its confirm page (7.2) |
| [ADR-010-mcp-sign-in.md](ADR-010-mcp-sign-in.md) | ADR-010: how an MCP client signs in as the employee, and what was rejected |
| [AGENT_SDK_COMPARISON.md](AGENT_SDK_COMPARISON.md) | the Claude Agent SDK trial and the comparison with our own loop, ADR-011 |
| [MCP_DEMO.md](MCP_DEMO.md) | demo guide: Claude Code (and ChatGPT) as the second client; requesting leave from ChatGPT (7.2) |
| [TEST_REPORT_MCP_REQUEST_LEAVE.md](TEST_REPORT_MCP_REQUEST_LEAVE.md) | Phase 7.2: the eleven checks of request_leave with real results |
| [ACTIONS.md](ACTIONS.md) | actions with approvals (Phase 6): the graph, who decides what, the Horilla endpoints and how they were verified, the tables, exactly once, demo, ADR-009, limits |
| [TEST_REPORT_ACTIONS.md](TEST_REPORT_ACTIONS.md) | Phase 6 results: the eight checks, every suite run again, the evaluator scorecard |
| [BASELINE.md](BASELINE.md) | Git state before any change, for the Stage 12 comparison |
