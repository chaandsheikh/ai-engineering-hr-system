# ADR 001: the evaluator is a folder in this repository, not a new one

**Status:** accepted.

**Context.** The evaluator has to be independent of the assistant: the app's own tests import its code, so one mistake
can hide in both. A separate repository would make that independence obvious.

**Decision.** One folder, `independent-evaluator`, with its own Python project. Independence is kept by rules that are
checked, not by distance:

- a test reads every import: only the standard library, httpx, PyYAML and pytest are allowed;
- questions go only through Horilla's sign-in page and the assistant's panel address;
- on GitHub a change is marked with the cards, graders and limits that are already on main.

**Why not a new repository.** One pull request can be tested as one thing, with no second version to keep in step. A
separate repository would need a token to start the check and report back, which is one more secret in a public project.

**What it costs.** One pull request can change the assistant and the evaluator together. The gate still marks it with
main's evaluator, so a lowered limit only counts for the *next* pull request: read changes to this folder with care.
