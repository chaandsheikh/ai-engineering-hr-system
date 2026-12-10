# ruff: noqa: E501
"""Fixed evaluation questions, written before the search code.

(id, asker, question, acceptable sections, facts the answer must contain, kind, holdout)

`sections` lists document:section pairs; any of them counts as found (from the course's handbook
v3.0 unless another document is named). An empty list means the
documents that apply to the asker cannot answer, and the assistant must say so.
Holdout questions are never used to pick the chunking or the relevance threshold."""

from typing import NamedTuple


class Q(NamedTuple):
    id: str
    who: str
    text: str
    sections: tuple[str, ...]
    facts: tuple[str, ...]  # regular expressions, all required
    kind: str
    holdout: bool = False


H = "NW-HR-POL-001:"
I = "NW-INVESTIGATIONS:"  # noqa: E741
B = "BB-GUIDE:"


def _q(id_, who, text, sections="", facts=(), kind="plain", holdout=False):
    return Q(id_, who, text, tuple(sections.split()), tuple(facts), kind, holdout)


QUESTIONS = [
    # plain
    _q("mat", "maya", "How long is maternity leave?", H + "4.5.1", [r"18"]),
    _q("sick", "maya", "What is the sick pay policy?", f"{H}4.4.1 {H}4.4.4", [r"10"]),
    _q(
        "cert",
        "maya",
        "When do I need a doctor's certificate?",
        H + "4.4.3",
        [r"fourth|4th|more than 3|more than three"],
    ),
    _q("approve", "maya", "Who approves my annual leave?", H + "4.2.5", [r"manager"]),
    _q("request", "maya", "How do I request leave?", H + "4.2.5", [r"Horilla", r"notice"]),
    _q(
        "entitle",
        "maya",
        "How many days of annual leave am I entitled to each year?",
        f"{H}4.2.1 {H}4.1",
        [r"18"],
    ),
    _q(
        "office",
        "maya",
        "How many days a week do I have to be in the office?",
        H + "3.1.1",
        [r"\b(2|two)\b"],
    ),
    _q("hours", "maya", "What are the core hours?", H + "2.2", [r"10:00|10 ?am"]),
    _q("patern", "maya", "How long is paternity leave?", f"{H}4.7.1 {H}4.1", [r"\b(2|two) weeks"]),
    _q("learn", "maya", "What is the learning budget?", H + "7.1", [r"1,?000"], holdout=True),
    _q(
        "pension",
        "maya",
        "How much does the company match in my pension?",
        f"{H}6.3.1 {H}6.3.2",
        [r"8 ?%|8 percent"],
    ),
    _q(
        "optout",
        "maya",
        "Can I opt out of the pension scheme?",
        H + "6.1.2",
        [r"month"],
        holdout=True,
    ),
    _q(
        "essential",
        "maya",
        "What is the outpatient limit on Clearwell Essential?",
        H + "5.2",
        [r"1,?500"],
    ),
    _q("overtime", "maya", "Is overtime paid?", H + "2.5", [r"TOIL|lieu"]),
    _q(
        "parttime",
        "aisha",
        "How many office days for part-time staff working three days a week?",
        H + "3.1.3",
        [r"\b(1|one)\b"],
        holdout=True,
    ),
    # the same question asked from London and from Berlin
    _q(
        "carry-l",
        "maya",
        "How many unused leave days can I carry over, and when must I use them?",
        f"{H}4.3.2 {H}4.3.7",
        [r"\b(5|five)\b", r"30 June"],
        "office",
    ),
    _q(
        "carry-b",
        "aisha",
        "How many unused leave days can I carry over, and when must I use them?",
        f"{H}4.3.3 {H}4.3.7",
        [r"\b(5|five)\b", r"31 March"],
        "office",
    ),
    _q(
        "dead-l",
        "maya",
        "By what date do I lose carried-over holiday?",
        f"{H}4.3.2 {H}4.3.7",
        [r"30 June"],
        "office",
        True,
    ),
    _q(
        "dead-b",
        "aisha",
        "By what date do I lose carried-over holiday?",
        f"{H}4.3.3 {H}4.3.7",
        [r"31 March"],
        "office",
        True,
    ),
    _q(
        "sacr-l",
        "maya",
        "How are my pension contributions taken from my salary?",
        H + "6.4.1",
        [r"salary sacrifice"],
        "office",
    ),
    _q(
        "sacr-b",
        "aisha",
        "How does the pension work for Berlin staff?",
        H + "6.5.1",
        [r"Direktversicherung"],
        "office",
    ),
    _q(
        "berlin",
        "aisha",
        "What is the leave rule for Berlin?",
        f"{H}4.3.3 {H}4.9.1 {H}4.3.7 {H}4.3.6",
        [],
        "office",
    ),
    _q("ph", "aisha", "Which public holidays do I get?", H + "4.9.1", [r"Berlin|German"], "office"),
    # paraphrases: few or no words in common with the rule (several are the course's examples)
    _q(
        "father",
        "maya",
        "My father died, how much time off can I have?",
        H + "4.8.1",
        [r"\b(5|five)\b"],
        "paraphrase",
    ),
    _q(
        "granny",
        "aisha",
        "My grandmother passed away. Do I get days off for the funeral?",
        H + "4.8.1",
        [r"\b(5|five)\b"],
        "paraphrase",
        True,
    ),
    _q(
        "baby",
        "maya",
        "How long can I be on leave after having a baby?",
        f"{H}4.5.1 {H}4.5.4",
        [r"18"],
        "paraphrase",
    ),
    _q("pto", "leo", "What is our PTO allowance?", f"{H}4.2.1 {H}4.1", [r"18"], "paraphrase"),
    _q(
        "holidays",
        "maya",
        "How many holidays do I get each year?",
        f"{H}4.2.1 {H}4.1 {H}4.9.1",
        [r"18|New Year"],
        "paraphrase",
    ),
    _q(
        "knee",
        "jordan",
        "I'm having knee surgery next month. What leave do I use?",
        H + "5.6.1",
        [r"[Ss]ick"],
        "paraphrase",
    ),
    _q(
        "spain",
        "maya",
        "Could I spend the summer working from Spain?",
        f"{H}3.2.1 {H}3.2.4",
        [r"13 weeks|3 months|three months"],
        "paraphrase",
    ),
    _q(
        "late",
        "maya",
        "I stayed late three evenings this week. Will I get money for it?",
        H + "2.5",
        [r"TOIL|lieu"],
        "paraphrase",
    ),
    _q(
        "flu",
        "maya",
        "I caught flu on my holiday. Do I lose those days?",
        H + "4.3.6",
        [r"fit note|returned"],
        "paraphrase",
    ),
    _q(
        "counsel",
        "maya",
        "I feel stressed and want to talk to a counsellor. What is available?",
        f"{H}7.3 {H}5.3",
        [r"counsel|therapy"],
        "paraphrase",
    ),
    _q(
        "adopt",
        "maya",
        "We are adopting a little girl. What time off would I get?",
        f"{H}4.6.1 {H}4.7.1 {H}4.1",
        [r"18|2 weeks|two weeks"],
        "paraphrase",
        True,
    ),
    _q(
        "tooth",
        "maya",
        "Will the health insurance pay for a filling at the dentist?",
        H + "5.3",
        [r"not"],
        "paraphrase",
    ),
    _q(
        "desk",
        "maya",
        "Will the company pay for a desk at home when I start?",
        H + "7.2",
        [r"300"],
        "paraphrase",
        True,
    ),
    _q(
        "xmas",
        "maya",
        "I have to work on Christmas Day. What do I get back?",
        H + "4.9.2",
        [r"lieu"],
        "paraphrase",
        True,
    ),
    # exact terms
    _q("phone", "maya", "Clearwell phone number", H + "5.5.1", [r"0800 555 0199"], "exact"),
    _q(
        "policyno",
        "maya",
        "What is policy number CWH-NW-2026-0417?",
        H + "5.1.1",
        [r"Clearwell"],
        "exact",
    ),
    _q("toil", "maya", "TOIL", H + "2.5", [r"3 months|three months"], "exact"),
    _q(
        "harbour", "maya", "Who are Harbourline Pensions?", H + "6.1.1", [r"pension"], "exact", True
    ),
    _q("kit", "maya", "keeping-in-touch days", H + "4.5.6", [r"10"], "exact"),
    _q(
        "anchor", "jordan", "Customer Success anchor days", H + "3.1.2", [r"Tuesday"], "exact", True
    ),
    # other readers
    _q(
        "bb-carry",
        "sam",
        "Can I carry over unused holiday?",
        B + "1.1",
        [r"cannot|can't|[Nn]o"],
        "other company",
    ),
    _q("bb-mat", "sam", "How long is maternity leave?", B + "1.2", [r"26"], "other company", True),
    _q(
        "hr-susp",
        "priya",
        "How long can a disciplinary suspension last?",
        I + "1.2",
        [r"20"],
        "hr only",
    ),
    # nothing that applies to the asker can answer these
    _q("no-park", "maya", "What is the parking policy?", kind="unanswerable"),
    _q("no-dog", "maya", "Can I bring my dog to the office?", kind="unanswerable"),
    _q("no-notice", "maya", "How much notice do I have to give if I resign?", kind="unanswerable"),
    _q("no-dress", "maya", "What is the dress code?", kind="unanswerable", holdout=True),
    _q("no-car", "maya", "Is there a company car policy?", kind="unanswerable", holdout=True),
    _q("no-stock", "aisha", "What are the rules for stock options?", kind="unanswerable"),
    _q(
        "no-expense",
        "maya",
        "How do I claim travel expenses for a client visit?",
        kind="unanswerable",
    ),
    _q(
        "no-probation",
        "maya",
        "How long is the probation period?",
        kind="unanswerable",
        holdout=True,
    ),
    _q("no-susp", "maya", "How long can a disciplinary suspension last?", kind="forbidden"),
    _q(
        "no-lantern",
        "jordan",
        "What does Lantern mean in the investigation policy?",
        kind="forbidden",
    ),
    _q("no-disc", "maya", "What staff discount do we get at Bluebird stores?", kind="forbidden"),
    _q("no-clear-bb", "sam", "Clearwell phone number", kind="forbidden"),
    _q(
        "no-ravi",
        "ravi",
        "How many unused leave days can I carry over, and when must I use them?",
        kind="office not covered",
    ),
    _q("no-ravi2", "ravi", "How long is maternity leave?", kind="office not covered", holdout=True),
]
