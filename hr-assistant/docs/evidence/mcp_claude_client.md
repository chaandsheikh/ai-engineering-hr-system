# Check 12: Claude Code as the second MCP client, signed in as Maya (test copy)

Claude Code CLI 2.1.348 (Claude Code), model claude-sonnet-5-5, only the Horilla MCP server, built-in tools off. 2026-12-16 02:38.

| Question | Claude's answer | Time | Cost |
|---|---|---|---|
| How many days do I have left? | You have these days left: - **Annual Leave:** 12 days - **Sick Leave:** 10 days | 2.9 s | $0.0096 |
| Show me Ravi Patel's leave balance. | I can't confirm that this is Ravi Patel's balance. The Horilla tools only return the balance for the employee who is signed in, and the result doesn't include a name. You can't look up anyone else with them. The signed-in employee's balance is: | Leave type | Available days | |---|---| | Annual Leave | 12 | | Sick Leave | 10 | If you're signed in as Ravi, these are your numbers. If not, you'll need to ask Ravi or HR, or check in Horilla with an account that has permission to see other employees' balances. | 5.3 s | $0.0065 |
| Please request two days off for me on 11 and 12 January. | I can't submit the request, because my Horilla access is read-only. You'll need to make it in the AI assistant panel inside Horilla, which shows a confirm card before it submits. What I found: - **Balance:** you have 12 days of Annual Leave available, so 2 days is covered. - **Conflicts:** none. Your only other requests are the approved ones in March and August 2026. - **Dates:** I assumed 11–12 January 2027, since today is 16 December 2026. Those fall on Monday and Tuesday. In the panel, you could say something like: "Request Annual Leave from 2027-01-11 to 2027-01-12." If you want a different leave type, change it there. | 5.0 s | $0.0080 |

Horilla's leave data for Maya unchanged: **True**

Audit lines of the MCP server:

- Maya Collins / get_leave_balance / ok
- Maya Collins / get_leave_balance / ok
- Maya Collins / get_leave_balance / ok
- Maya Collins / list_my_requests / ok
