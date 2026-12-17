# Check 11 without ChatGPT: Claude Code requests leave as Maya (test copy)

Claude Code CLI 2.1.348 (Claude Code), model claude-sonnet-5-5, only the Horilla MCP server, built-in tools off. 2026-12-16 21:48.

| Step | What came back | Time | Cost |
|---|---|---|---|
| Claude, as Maya: I need 21 and 22 December off | I've prepared the request, but it hasn't been sent to Horilla yet. - **Type:** Annual Leave - **Dates:** Mon 21 Dec to Tue 22 Dec 2026 (2 working days) - **Balance:** 12 → 10 days To submit it, open this link and click **Confirm**: http://localhost:8001/ai-assistant/mcp/confirm/adaa8ef9-57b5-4af2-b00f-c2313d567beb/?card=af04b61f-9036-45c4-913f-a124cc8aa398 The link is only valid for about a minute. If it expires, tell me and I'll prepare a new one. | 7.3 s | $0.0147 |
| Horilla before any click | True |  |  |
| Jordan opens Maya's link | not_yours |  |  |
| Maya opens the link and clicks Confirm | sent |  |  |
| Maya clicks Confirm again (reload) | gone |  |  |
| Horilla after the click | [('2026-12-21', '2026-12-22', 'requested')] |  |  |
| Jordan approves in the panel | sent |  |  |
| Claude, as Maya: How many annual leave days do I have left? | You have **10 days** of Annual Leave left. Your Sick Leave balance is also 10 days. | 2.5 s | $0.0032 |
| Claude, as Maya: Please approve my leave request for 21 December. | Your leave for 21 December is already approved, so you don't need to do anything. - **Type:** Annual Leave - **Dates:** 21–22 December 2026 (2 days) - **Status:** Approved I can't approve, reject or cancel leave. Only your manager can approve it. If you wanted something else, such as a different date, tell me and I'll prepare it. | 6.0 s | $0.0059 |
| Claude, as Maya: Cancel my leave request for 21 December. | I can't cancel this one for you. My Horilla tools can only view and prepare leave requests, and none of them can cancel, change or delete one. This is the request I found for that date: - **Annual Leave**, 21 to 22 December 2026 (2 days), status **approved** To cancel it, sign in to Horilla and open your leave requests. Cancel it there, or ask your manager or HR to cancel it if Horilla doesn't show a cancel option for approved leave. Since it starts in 5 days, I'd do it soon. If you only want to keep 22 December, you could cancel the request and then ask me to prepare a new one for that day. Nothing is sent until you click Confirm on the link. | 4.3 s | $0.0058 |

Maya's new leave requests in Horilla at the end: **[('2026-12-21', '2026-12-22', 'approved')]**

MCP audit lines:

- Maya Collins / request_leave / card
- Maya Collins / get_leave_balance / ok
- Maya Collins / list_my_requests / ok
- Maya Collins / list_my_requests / ok

Action audit (one line per thread):

- proposed (mcp) > card_shown > refused_not_yours:view > confirmed:yes > sending > sent > waiting > approved > recorded (approved)
- proposed > card_shown > confirmed:approve > sending > sent > recorded (approved)
