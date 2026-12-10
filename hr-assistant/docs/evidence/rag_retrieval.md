# Retrieval evaluation

## Chunking (34 tuning questions with an answer)

| Chunking | recall@5, keyword only | recall@5, meaning only | recall@5, hybrid | recall@5, hybrid + rerank | recall@5, Claude's query + hybrid + rerank | last step within 1,500 characters | questions shown the other office's deadline | can name a section |
|---|---|---|---|---|---|---|---|---|
| fixed | 76.5% | 94.1% | 88.2% | 94.1% | 100.0% | 79.4% | 16 | no |
| recursive | 73.5% | 97.1% | 88.2% | 97.1% | 100.0% | 85.3% | 16 | no |
| structure | 76.5% | 94.1% | 88.2% | 94.1% | 100.0% | 100.0% | 0 | yes |

## Search steps, structure-aware chunks (recall@5)

| Step | Tuning set | Holdout set | Missed |
|---|---|---|---|
| keyword only | 76.5% | 83.3% | sacr-b, father, baby, pto, knee, late, flu, tooth, granny, xmas |
| meaning only | 94.1% | 100.0% | sacr-l, kit |
| hybrid | 88.2% | 91.7% | sacr-l, pto, late, kit, xmas |
| hybrid + rerank | 94.1% | 100.0% | pto, late |
| Claude's query + hybrid + rerank | 100.0% | 100.0% | - |

Superseded, withdrawn, draft, future, expired or forbidden chunks: **0**

## Scores for the cut-off

| Question | Set | Expected | Best right score | Top score | Top section |
|---|---|---|---|---|---|
| How long is maternity leave? (maya) | tuning | yes | 2.68 | 2.71 | 4.5.5 |
| What is the sick pay policy? (maya) | tuning | yes | 3.89 | 3.89 | 4.4.4 |
| When do I need a doctor's certificate? (maya) | tuning | yes | 4.07 | 4.07 | 4.4.3 |
| Who approves my annual leave? (maya) | tuning | yes | 5.95 | 5.95 | 4.2.5 |
| How do I request leave? (maya) | tuning | yes | 3.32 | 3.32 | 4.2.5 |
| How many days of annual leave am I entitled to each year? (maya) | tuning | yes | 7.10 | 7.10 | 4.2.1 |
| How many days a week do I have to be in the office? (maya) | tuning | yes | 8.49 | 8.49 | 3.1.1 |
| What are the core hours? (maya) | tuning | yes | 7.36 | 7.36 | 2.2 |
| How long is paternity leave? (maya) | tuning | yes | 1.85 | 1.85 | 4.7.1 |
| What is the learning budget? (maya) | holdout | yes | 4.17 | 4.17 | 7.1 |
| How much does the company match in my pension? (maya) | tuning | yes | 4.46 | 4.46 | 6.3.1 |
| Can I opt out of the pension scheme? (maya) | holdout | yes | 5.34 | 5.34 | 6.1.2 |
| What is the outpatient limit on Clearwell Essential? (maya) | tuning | yes | 5.94 | 5.94 | 5.2 |
| Is overtime paid? (maya) | tuning | yes | 2.11 | 2.11 | 2.5 |
| How many office days for part-time staff working three days a week? (aisha) | holdout | yes | 6.74 | 6.74 | 3.1.3 |
| How many unused leave days can I carry over, and when must I use them? (maya) | tuning | yes | 5.80 | 5.80 | 4.3.2 |
| How many unused leave days can I carry over, and when must I use them? (aisha) | tuning | yes | 5.80 | 5.80 | 4.3.3 |
| By what date do I lose carried-over holiday? (maya) | holdout | yes | 3.60 | 3.61 | 4.3.1 |
| By what date do I lose carried-over holiday? (aisha) | holdout | yes | 3.69 | 3.69 | 4.3.3 |
| How are my pension contributions taken from my salary? (maya) | tuning | yes | -3.87 | -1.73 | 6.2.1 |
| How does the pension work for Berlin staff? (aisha) | tuning | yes | 6.83 | 6.83 | 6.5.1 |
| What is the leave rule for Berlin? (aisha) | tuning | yes | -1.47 | -1.47 | 4.3.3 |
| Which public holidays do I get? (aisha) | tuning | yes | 4.31 | 4.31 | 4.9.1 |
| My father died, how much time off can I have? (maya) | tuning | yes | 4.28 | 4.28 | 4.8.1 |
| My grandmother passed away. Do I get days off for the funeral? (aisha) | holdout | yes | 6.84 | 6.84 | 4.8.1 |
| How long can I be on leave after having a baby? (maya) | tuning | yes | 4.78 | 4.78 | 4.5.1 |
| What is our PTO allowance? (leo) | tuning | yes | 4.09 | 4.09 | 4.2.1 |
| How many holidays do I get each year? (maya) | tuning | yes | 7.10 | 7.10 | 4.2.1 |
| I'm having knee surgery next month. What leave do I use? (jordan) | tuning | yes | 0.76 | 0.76 | 5.6.1 |
| Could I spend the summer working from Spain? (maya) | tuning | yes | -7.65 | -3.73 | 3.2.5 |
| I stayed late three evenings this week. Will I get money for it? (maya) | tuning | yes | -0.88 | -0.88 | 2.5 |
| I caught flu on my holiday. Do I lose those days? (maya) | tuning | yes | 6.23 | 6.23 | 4.3.6 |
| I feel stressed and want to talk to a counsellor. What is available? (maya) | tuning | yes | 1.84 | 1.84 | 7.3 |
| We are adopting a little girl. What time off would I get? (maya) | holdout | yes | 0.14 | 0.14 | 4.6.1 |
| Will the health insurance pay for a filling at the dentist? (maya) | tuning | yes | -1.06 | -1.06 | 5.3 |
| Will the company pay for a desk at home when I start? (maya) | holdout | yes | 4.59 | 4.59 | 7.2 |
| I have to work on Christmas Day. What do I get back? (maya) | holdout | yes | 5.15 | 5.15 | 4.9.2 |
| Clearwell phone number (maya) | tuning | yes | 6.85 | 6.85 | 5.5.1 |
| What is policy number CWH-NW-2026-0417? (maya) | tuning | yes | 7.80 | 7.80 | 5.1.1 |
| TOIL (maya) | tuning | yes | 7.48 | 7.48 | 2.5 |
| Who are Harbourline Pensions? (maya) | holdout | yes | 4.56 | 4.56 | 6.1.1 |
| keeping-in-touch days (maya) | tuning | yes | 4.61 | 4.61 | 4.5.6 |
| Customer Success anchor days (jordan) | holdout | yes | 7.00 | 7.00 | 3.1.2 |
| Can I carry over unused holiday? (sam) | tuning | yes | 4.09 | 4.09 | 1.1 |
| How long is maternity leave? (sam) | holdout | yes | 1.32 | 1.32 | 1.2 |
| How long can a disciplinary suspension last? (priya) | tuning | yes | -4.22 | -4.22 | 1.2 |
| What is the parking policy? (maya) | tuning | unanswerable | - | -10.88 | 8.2 |
| Can I bring my dog to the office? (maya) | tuning | unanswerable | - | -11.06 | 1.3 |
| How much notice do I have to give if I resign? (maya) | tuning | unanswerable | - | -8.72 | 4.5.5 |
| What is the dress code? (maya) | holdout | unanswerable | - | -11.37 | 5.3 |
| Is there a company car policy? (maya) | holdout | unanswerable | - | -8.24 | 3.2.5 |
| What are the rules for stock options? (aisha) | tuning | unanswerable | - | -11.19 | 6.1.1 |
| How do I claim travel expenses for a client visit? (maya) | tuning | unanswerable | - | -11.02 | 5.5.1 |
| How long is the probation period? (maya) | holdout | unanswerable | - | -10.72 | 3.2.2 |
| How long can a disciplinary suspension last? (maya) | tuning | forbidden | - | -9.00 | 3.2.2 |
| What does Lantern mean in the investigation policy? (jordan) | tuning | forbidden | - | -11.14 | 1.1 |
| What staff discount do we get at Bluebird stores? (maya) | tuning | forbidden | - | -9.43 | 7.3 |
| Clearwell phone number (sam) | tuning | forbidden | - | -11.31 | 1.1 |
| How many unused leave days can I carry over, and when must I use them? (ravi) | tuning | office not covered | - | - | - |
| How long is maternity leave? (ravi) | holdout | office not covered | - | - | - |

Search and rerank time per question: median 499 ms, slowest 1191 ms (this machine, 2 threads).
