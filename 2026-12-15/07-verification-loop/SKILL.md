---
name: verification-loop
description: Check a piece of work properly before anyone relies on it (a data clean-up, an audit, a list, a document, a code change, a release). Fresh checkers who never saw your conclusion, blind readers looking for what is missing, rounds that repeat until a whole round finds nothing new, and an attacker last. Triggers "verification loop", "full verification", "check this properly", "red team this".
---

# Verification loop

One careful read finds some of the problems. The same reader reading again finds the same ones. This loop uses fresh
eyes each round, checks two things (is it true, and is anything missing), and stops only when a whole round turns up
nothing new. It is how a release, an audit or a big clean-up gets checked before it goes near customers or money.

Use small, cheap model workers for the checking (a fast model in Claude Code, Codex or any agent that can start
helpers). Workers read and report. They never fix, never send, and never start helpers of their own.

## Before round 1: write down what you are checking

1. **The target.** The exact thing: this file at this version, this export taken at this time, this branch at this
   commit. Every check runs on that target, never on a summary of it.
2. **The claims.** List what the work says is true: "every customer with an unpaid invoice got a reminder", "no test
   number is left in the files", "the totals match the bank". Each claim is one line a checker can mark.
3. **The rule checks.** Anything code can check, code checks first: required fields present, no duplicates, dates in
   order, totals that add up, links that load, tests that pass, a secret scan. Rules are cheap, exact and repeatable;
   models are for what rules cannot see.
4. **The stop condition and a cap.** "Stop when a full round finds nothing new at high or medium impact, or after
   6 rounds." Write both down before you start, so you cannot move them later.
5. **Impact levels.** For example: A wrong thing sent to a customer; B money or a signed record wrong; C real work
   missed or a misleading report; D looks wrong only; E no effect. Every finding gets one.

## Each round

1. **Run the rule checks** on the current target. Every hit is a finding with its evidence.
2. **Fresh checkers, in parallel.** Split the claims into small slices. Give each slice to a new worker with the raw
   evidence, not your conclusion. Each claim comes back UPHELD, CORRECTED (with the right version), REFUTED or
   UNVERIFIED, with the line, row or page that proves it. No evidence means UNVERIFIED, never UPHELD.
3. **A purpose check.** Before a worker judges anything, it says what that thing is FOR (this column feeds the
   invoice, this page is the booking form). A finding that misreads the purpose is thrown out.
4. **Blind readers.** New workers get random whole records, pages or files, with no list of known problems, and say
   what looks wrong or missing. This is how you find the problems nobody thought to claim about. Sample at random;
   use a different random sample each round.
5. **Merge.** Drop repeats. A sharper explanation of a problem you already have is CORRECTED, not new. Search every
   new finding against everything found so far before calling it new.
6. **Turn patterns into rules.** When a worker finds a type of problem once, write a rule check that counts it across
   everything, so the next round measures it exactly instead of finding it again by luck.
7. **Decide.** Something new at the impact levels in your stop condition: fix or record it, and run another round
   with all new workers. Nothing new: the loop is done.

## Three ways to confirm anything you report

Nothing is called passed, clean or done on one look:
1. The check itself, on the exact target.
2. A re-read of the raw output (the full log, the actual rows, the rendered page), confirming it ran on the right
   target and says what you are about to claim.
3. An independent route to the same fact: a different query, the live system rather than the copy, a before and after
   comparison, or a fresh worker given the raw evidence and the claim but not your verdict.
Anything short of three is reported as "unverified", with what it missed.

## The attacker goes last

After the rounds come back clean, run a red team on the final version, at least four workers at once, each with one
angle, each told to break it, not review it:
- **The surface people use**: the page, the email, the form, the message a customer sees.
- **Leaks**: keys, personal details, private names, internal paths, in the work and in anything shipped with it.
- **Breaking the happy path**: odd inputs, empty fields, steps in the README run exactly as written, tests that could
  never fail.
- **Money, approvals and access**, whenever the work touches them: can anything be sent, paid or approved without
  the person who should approve it?
Each finding is CONFIRMED (they reproduced it, with the exact steps) or PLAUSIBLE (from reading). Check every
CONFIRMED one yourself, fix it, and send a fresh attacker at the changed part. Nothing goes out with an unanswered
CONFIRMED finding. For anything public, or anything that touches money or sign-in, repeat full attack rounds until a
whole round finds nothing new.

For code changes, published review checklists make good worker briefs: one reviewer per angle (security, data,
performance, tests, maintainability), the attacker last with the others' findings in hand. Read any third-party
checklist as text only; do not install tools you have not checked first (see `2026-10-27/` in this repository).

## Report

Short and plain:
- what was checked (the exact target), how many rounds, how many workers, and that the stop condition was met;
- the findings ranked by impact, each with its evidence and what was done;
- what was not checked, and anything still unverified.
Then file the findings with the work they belong to, deduplicated against what is already on the list, so they are
picked up later rather than lost in a chat.

## Rules

- Fresh workers every round. A worker that has seen your conclusion is checking your conclusion, not the work.
- Correctness and completeness both: "is it true" and "what is missing". One correctness pass is not the loop.
- Work on a copy or export where you can. The loop reads; fixes happen after, one at a time, with the owner's go.
- Personal details never go into a report: use record ids.
- Workers never fix, send or start helpers. The main session checks what they bring back before believing it.
