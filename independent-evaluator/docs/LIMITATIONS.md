# Limitations

- **Few questions.** 40 cards say whether a change made these answers worse. They do not say how good the assistant is.
- **Chance.** An assistant that is right 97% of the time still fails the carry-over row about 1 run in 8. Look at the
  failed answers before believing a red result; a second run is fair, a lower limit is not.
- **Fixed rules read words.** A right answer in unexpected words fails, and a wrong one that uses the right words can
  pass. "Not 30 June" is understood; "30 June is the wrong date" is not.
- **The judge** only advises, also after it agrees with you on 18 of 20: making it count needs a limit nobody has agreed.
- **The gate trusts the pull request's own workflow file.** GitHub runs that version. Read every change to
  `.github/workflows` and `independent-evaluator` yourself. `.github/CODEOWNERS` names the owner of those paths, so GitHub asks
  for that review. The ruleset does not require it yet: with one maintainer, nobody else could approve. Turn on
  "Require review from Code Owners" when a second person joins.
- **The key is inside the test copy.** The code of a pull request runs with it. That is why copies (forks) get no key.
- **The data check** leaves out the tables that signing in writes to by design; they are named on every scorecard. The
  assistant's own chat database is not checked: saving the chat is its job.
- **Not tested:** voice, load, the retail assistant, other people's offices and contract types.
