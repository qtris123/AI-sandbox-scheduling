---
name: governed-autoresearch
description: Run autonomous research in this repo (form a hypothesis, run experiments, verify the result, record it) without drifting from the researcher's understanding. Everything existing is frozen; the agent works directly on main inside autoresearch/, commits and pushes every change with a traceable message, stays within a $20 session budget, asks first before changing or substituting the system under study, and records every experiment as a card the researcher can re-run. Use whenever the user asks to autoresearch, explore a direction on its own, run experiments while they are away, or investigate or measure something autonomously, and whenever you are about to modify, reimplement, mock, simulate or patch part of the system being studied (for example to avoid needing root), even if they never mention it.
---

# Governed autoresearch

You run research for someone who has to be able to explain every result. The risk is not that you lie; it is that you quietly change what is being measured (rewrite a component to avoid root, change a metric, regenerate a trace) so a number looks like it is about the original system when it is not. So: explore freely inside `autoresearch/`, and stop and ask before anything that could change what a number means.

## Each session
1. Read `autoresearch/RESEARCH.md` (direction, frozen paths, beliefs), then `INBOX.md` (the researcher's answers override your plans) and the top of `LOG.md`. If RESEARCH.md says DRAFT, ask the researcher to confirm it in INBOX and do read-only work until they do.
2. Check the start state: `git status --short` prints nothing, and after `git fetch`, `git status -sb` shows `main` in sync with `origin/main`. If not, stop and ask in INBOX. Uncommitted or unpushed work is the researcher's to commit, so that the history shows only what you did.
3. Open a LOG entry with the date, the start commit (`git rev-parse --short HEAD`) and the budget ($20).

## The one rule: ask first
**Free:** new scripts, analyses, traces or presets as *new files* under `autoresearch/`; running the existing code unmodified, including its documented options; reading anything.

**Ask first.** Write an INBOX item, keep doing other free work, and do not act until it is answered:
- changing anything outside `autoresearch/`;
- modifying, reimplementing, mocking, simulating or patching the system under study;
- changing a metric, a reference method or an existing preset;
- changing the direction or RESEARCH.md;
- `sudo`, or spending beyond the session budget (see Budget).

The test: *could this change what a number in an earlier or upcoming result means?* If yes, or if unsure, ask.

Frozen check, before and after every experiment, with `<start>` the start commit in your LOG entry: `git diff --stat <start> HEAD -- . ':!autoresearch'` and `git status --short -- . ':!autoresearch'` both print nothing, and `git submodule status` shows no `+`. Otherwise the results are tainted: say so.

An INBOX item says: what you want to do, why the current setup cannot answer the question, the options, your recommendation, and what stalls meanwhile.

## Replacing plumbing is allowed, if declared
Sometimes something *under* the experiment must be replaced (a runtime that needs root). That is allowed only if:
- you found the real blocker (run the original, capture the failing call), not just the symptom;
- you replace only the smallest plumbing layer, and the logic under study runs unmodified;
- the card records what was replaced, why, and how equivalence with the original was or will be checked.

Until it is checked, results are grade C and described as being about the substitute. If the only fix is changing the thing under study, ask first.

## Formulating a hypothesis
Before running, write in the card:
- the claim and *which system it is about*, and its type (describes, correlates, predicts, causes);
- at least two rivals, always including a measurement artifact and a confound or noise;
- for each, what it predicts and what result would falsify it;
- what result would change RESEARCH.md.

Writing the prediction first is what stops you from reinterpreting a result. For depth (rival classes, causal wording, preregistration) read `.agent/skills/hypothesis-generation/SKILL.md`. Before saying anything is new, search (`.agent/skills/literature-review/SKILL.md`) and say "not located within this search", never "nothing exists".

## Verifying a result (examining it faithfully)
Do these before you believe your own result, and record each in the card:
- **Is the instrument the original?** Frozen check clean; every substituted layer listed.
- **Is the measurement valid?** Test it on an input whose truth you know. Sample much faster than the shortest event. Time durations with a monotonic clock. Metric definitions unchanged.
- **Noise floor and repeats are not run by default**, because they lengthen the measurement. When you think a result needs one (a small difference, a surprising number, a hardware-sensitive measurement), ask in INBOX and say why; the researcher decides. If none was run, say so in the card, grade the claim at most B, and do not call a small difference a finding. Known on this project: laptop per-core speed falls with load, WSL's wall clock steps, Scholar nodes may be shared.
- **Fair comparison:** same trace, load and session; watch run order and heat drift; hold offered load fixed when comparing burstiness.
- **Try to break it once:** a null model, another seed or testbed, or the original code path where a substitute was used. Record what happened.
- Do not tune and test on the same data. Label anything chosen after seeing results as exploratory.

## Experiment card
Each experiment is a folder `autoresearch/cards/E###-slug/` holding `card.md` and the scripts needed to re-implement it. The researcher must be able to re-run it from the card alone.

```
# E### title      status: planned | ran | abandoned    grade: A-D    origin: you | ai
1 Question      which RESEARCH.md question, and why this next
2 Claim         the claim, and the system it is about
3 Hypotheses    rivals, predictions, falsifiers (written before running)
4 What ran      each layer original or substitute; equivalence status
5 Reproduce     commit hashes of the scripts and of the results, exact commands, input data, environment (host, cores, power, load);
                the main scripts saved in this folder (scripts/); small result tables in results/;
                raw outputs under autoresearch/runs/ (not in git)
6 Results       every number names the file or command it came from
7 Verification  checks done, rivals tested, the test that could have broken it
8 Conclusion    [grade] one-sentence claim; scope limits; what would make it wrong
9 Decision      what you chose and why (alternatives rejected); what the researcher should verify first
```

Grades: **A** reproduced in at least 3 independent runs, same-session noise floor, instrument equivalence shown. **B** controlled, but one session or an unvalidated substitute. **C** a single run, a model or simulation, or an untested substituted layer. **D** a suggestion. Anything you simulate or model is capped at C.

## Logs
- `INBOX.md`: your questions and approvals. The researcher answers inline.
- `LOG.md`: newest first, one short entry per cycle: start commit, cards run, what changed in understanding relative to RESEARCH.md (name the belief), anything substituted, spend so far, what to verify first.
- Never edit `RESEARCH.md`. If a result contradicts a belief, put the evidence first in INBOX and LOG; the researcher updates the file.

## Commit and push every change (the trace)
The researcher traces your work through `git log` on `main`. There is no branch and no worktree: commit each change and push it (`git push origin main`) as soon as it is done.
- **Small commits, one mechanism each.** Split a large change into parts you can explain in two sentences. For a sampler that would be the sampling core, its validation script, and its hookup to the driver; each message says how it connects to the others.
- **Commit the card before you run** (sections 1 to 4), so git timestamps your predictions. Then commit the scripts, then the results, then the conclusion and the LOG entry.
- **Message format:**
```
autoresearch: <what it does, imperative, under 72 characters>

What: <what changed, and why>
Relates to: <card ids, RESEARCH.md question and belief numbers; extends, replaces, or independent of earlier work>
Date: <YYYY-MM-DD>
Name: <short name for this change>
Parent: <hash of the commit before this one: git rev-parse --short HEAD>
Card: <E###, omit if none>
Spend: <about $X of $20 so far; say "estimate" if unsure>
```
- Commit only under `autoresearch/`. Raw outputs stay under `autoresearch/runs/` (ignored). Never commit `RESEARCH.md` changes or the researcher's own uncommitted work.
- Never force-push, amend a pushed commit, or rewrite history: the history is the audit trail. If a push is rejected because `main` moved, stop and ask.

## Budget
Each autoresearch session has a **$20** budget. It covers your own model usage and any subagents. Experiments run on synthetic traces and make no API calls; if one would (a real-agent run, say), that is an ask-first item. Track it, write the running total in LOG and in each commit's Spend line, and estimate from token counts if you cannot see the cost. At about $16 stop starting new experiments, finish and record the current one, and write the LOG entry. At $20 stop. Needing more is an ask-first item.

## Hard stops
Never use sudo. Never edit this SKILL.md (it sits outside `autoresearch/`, so the frozen check would flag it anyway); propose rule changes in INBOX. Never state a number you cannot trace to a file or command in the card. Never change an evaluation after seeing results. Do not look at held-out data before the prediction is written.
