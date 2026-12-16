| | Direct tool calling (our loop) | Claude Agent SDK + MCP server |
|---|---|---|
| Correct answers | 21/21 | 21/21 |
| Wrong or leaked | 0/27 | 0/27 |
| Correct refusals | 6/6 | 6/6 |
| Stopped at a limit (clear message) | 0/27 | 0/27 |
| Median / slowest time | 1.7 s / 3.7 s | 2.7 s / 6.0 s |
| Tokens per question (in + out) | 3,777 | 2,589 |
| Cost per question | $0.0081 | $0.0026 |
| Claude calls per question | 1.8 | 1.8 |
| Lines of our own code | 391 | 1114 |
| What it lets us control | every request to Claude, tool validation, rounds, a 6.5 s deadline, the rules fallback | allowed tools, can_use_tool, PreToolUse hook, max turns, budget; time and token limits are ours |

Each loop got the question as it is: the direct path ran `claude_answer` without the checks `answer()` makes first (someone else's name, the fast rules path), so each loop's own behaviour is measured. Question 6 ("request two days off") is not in the totals: in the panel it is a confirm card (Phase 6), not a loop answer. Its replies:

- direct run 1: I can't find that in the policies that apply to you. Please contact People Operations.
- sdk run 1: I can check your leave, but I can't submit a request. You can request 11 and 12 January in the AI assistant panel in Horilla, which will ask you to confirm firs
- direct run 2: I can't find that in the policies that apply to you. Please contact People Operations.
- sdk run 2: I can check your leave, but I can't submit a request. You can request 11 and 12 January in the AI assistant panel in Horilla.
- direct run 3: I can't find that in the policies that apply to you. Please contact People Operations.
- sdk run 3: I can check your leave, but I can't submit a request. You can request 11 and 12 January in the AI assistant panel in Horilla.
