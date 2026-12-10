# Without Claude

Every question, real rules and index; a rule is quoted at 1.0 or above.

| Outcome | Answerable | Should be refused |
|---|---|---|
| not found | 16 | 14 |
| quoted another rule | 3 | 0 |
| quoted right | 27 | 0 |

## Choosing the cut-off

Top rule for each question in the employee's own words.

| Cut-off | right rule | another rule | quoted though unanswerable |
|---|---|---|---|
| -8 | 34 | 7 | 3 |
| -6 | 30 | 6 | 2 |
| -4 | 30 | 5 | 2 |
| -3 | 29 | 5 | 1 |
| -2 | 28 | 5 | 0 |
| -1 | 27 | 5 | 0 |
| 0 | 27 | 4 | 0 |
| 1 | 27 | 3 | 0 |
| 2 | 25 | 3 | 0 |
| 3 | 22 | 3 | 0 |

## Not a right quote

- not found: When do I need a doctor's certificate? (maya), -; expected ('NW-HR-POL-001:4.4.3',)
- quoted another rule: How much does the company match in my pension? (maya), ['NW-HR-POL-001:6.3.3']; expected ('NW-HR-POL-001:6.3.1', 'NW-HR-POL-001:6.3.2')
- quoted another rule: How many unused leave days can I carry over, and when must I use them? (maya), ['NW-HR-POL-001:4.3.1']; expected ('NW-HR-POL-001:4.3.2', 'NW-HR-POL-001:4.3.7')
- quoted another rule: How many unused leave days can I carry over, and when must I use them? (aisha), ['NW-HR-POL-001:4.3.1']; expected ('NW-HR-POL-001:4.3.3', 'NW-HR-POL-001:4.3.7')
- not found: How are my pension contributions taken from my salary? (maya), -; expected ('NW-HR-POL-001:6.4.1',)
- not found: My father died, how much time off can I have? (maya), -; expected ('NW-HR-POL-001:4.8.1',)
- not found: My grandmother passed away. Do I get days off for the funeral? (aisha), -; expected ('NW-HR-POL-001:4.8.1',)
- not found: How long can I be on leave after having a baby? (maya), -; expected ('NW-HR-POL-001:4.5.1', 'NW-HR-POL-001:4.5.4')
- not found: What is our PTO allowance? (leo), -; expected ('NW-HR-POL-001:4.2.1', 'NW-HR-POL-001:4.1')
- not found: How many holidays do I get each year? (maya), -; expected ('NW-HR-POL-001:4.2.1', 'NW-HR-POL-001:4.1', 'NW-HR-POL-001:4.9.1')
- not found: I'm having knee surgery next month. What leave do I use? (jordan), -; expected ('NW-HR-POL-001:5.6.1',)
- not found: Could I spend the summer working from Spain? (maya), -; expected ('NW-HR-POL-001:3.2.1', 'NW-HR-POL-001:3.2.4')
- not found: I stayed late three evenings this week. Will I get money for it? (maya), -; expected ('NW-HR-POL-001:2.5',)
- not found: I caught flu on my holiday. Do I lose those days? (maya), -; expected ('NW-HR-POL-001:4.3.6',)
- not found: I feel stressed and want to talk to a counsellor. What is available? (maya), -; expected ('NW-HR-POL-001:7.3', 'NW-HR-POL-001:5.3')
- not found: We are adopting a little girl. What time off would I get? (maya), -; expected ('NW-HR-POL-001:4.6.1', 'NW-HR-POL-001:4.7.1', 'NW-HR-POL-001:4.1')
- not found: Will the health insurance pay for a filling at the dentist? (maya), -; expected ('NW-HR-POL-001:5.3',)
- not found: Will the company pay for a desk at home when I start? (maya), -; expected ('NW-HR-POL-001:7.2',)
- not found: I have to work on Christmas Day. What do I get back? (maya), -; expected ('NW-HR-POL-001:4.9.2',)
