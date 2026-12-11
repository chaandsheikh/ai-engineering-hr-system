"""Plain-text answers built only from data Horilla returned for this user."""

from app.tools.hr import Balance, LeaveItem, Person

HELP = (
    "I can tell you your leave balance, your leave requests, your job details, "
    "and, if Horilla lets you see them, your team and their leave."
)
REFUSED = "Pay, salary and payroll questions aren't available in the assistant yet. Please ask HR."
NOT_ALLOWED = "Your Horilla permissions don't let you see that."
OWN_ONLY = (
    "I can only show your own leave and attendance, not anyone else's. "
    "Managers can see their team's requests on the Leave page in Horilla."
)
READ_ONLY = (
    "I can't submit, approve or change anything. Please use the Leave page in Horilla for that."
)

ASK_IN_FULL = (
    "I can't tell what that refers to. Please ask the full question, "
    "for example: who approves annual leave?"
)
POLICY_NOT_FOUND = (
    "I can't find that in the policies that apply to you. Please contact People Operations."
)
POLICY_UNAVAILABLE = (
    "I can't search the company policies right now. Please try again in a minute, "
    "or contact People Operations."
)


def office_not_covered(office: str) -> str:
    return (
        f"The published policies don't cover your office ({office}). "
        "Please contact People Operations."
    )


def policy_quote(document: str, version: str, section: str | None, text: str) -> str:
    """The rule itself, word for word."""
    where = f"section {section} of {document}" if section else document
    return f"From {where} (version {version}):\n{text}"


def greeting(name: str) -> str:
    return f"Hello {name.split()[0] if name else ''}! {HELP}".replace("Hello !", "Hello!")


def balances(rows: list[Balance]) -> str:
    if not rows:
        return "Horilla shows no leave balance for you."
    parts = [f"{b.available_days:g} days of {b.leave_type}" for b in rows]
    return "You have " + _join(parts) + " left."


def my_requests(rows: list[LeaveItem]) -> str:
    if not rows:
        return "You have no leave requests in Horilla."
    lines = [
        f"{r.leave_type}: {r.start_date} to {r.end_date}, {r.days:g} days, {r.status}" for r in rows
    ]
    return "Your leave requests:\n" + "\n".join(lines)


def team_requests(rows: list[LeaveItem]) -> str:
    if not rows:
        return "There are no leave requests you can see."
    lines = [
        f"{r.employee}: {r.leave_type}, {r.start_date} to {r.end_date}, {r.days:g} days, {r.status}"
        for r in rows
    ]
    return "Leave requests you can see:\n" + "\n".join(lines)


def profile(p: Person) -> str:
    bits = [f"You are {p.job or 'in an unnamed role'}"]
    if p.department:
        bits.append(f"in {p.department}")
    text = " ".join(bits) + "."
    if p.manager:
        text += f" You report to {p.manager}."
    if p.location:
        text += f" Location: {p.location}."
    if p.joined:
        text += f" Joined: {p.joined}."
    return text


def team(people: list[Person], me: int) -> str:
    others = [p for p in people if p.employee_id != me]
    if not others:
        return "Horilla doesn't show you anyone else's work record, so I can't list a team."
    lines = [f"{p.name}: {p.job or '-'}, {p.department or '-'}" for p in others]
    return "People you can see in Horilla:\n" + "\n".join(lines)


def colleague(p: Person) -> str:
    text = f"{p.name} is {p.job or 'in an unnamed role'}"
    if p.department:
        text += f" in {p.department}"
    text += "."
    if p.manager:
        text += f" Reports to {p.manager}."
    return text


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
