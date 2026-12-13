# What existing autoresearch tools do, and what this skill took from them

Background note, not read by the agent at run time. The skill itself is `.claude/skills/governed-autoresearch/SKILL.md`.

Surveyed 2026-12-11 by a research subagent that opened each page ([F] fetched and read, [S] search snippet only). I re-checked that the repositories at items 1, 2 and 4 and the arXiv papers EviBound (2511.05524), Evaluating Sakana's AI Scientist (2502.14297) and The More You Automate, the Less You See (2509.08713) exist; I did not read the other sources myself, so treat their descriptions as the survey's, not mine.

| Tool | What it is | Borrowed |
| --- | --- | --- |
| **karpathy/autoresearch** [F] | Agent edits one training script, trains for a fixed 5-minute budget, keeps the change only if validation loss improves; a `program.md` instruction file is the human's lever | One mutable thing, one frozen evaluator, a fixed budget as the comparability contract. Here: "`autoresearch/` is mutable, everything else is frozen" |
| **dnh33/autoresearch** (Claude Code skill) [F] | Hypothesis, edit, benchmark, keep or revert; benchmark prints `METRIC name=value`; append-only JSONL ledger that survives reverts; optional correctness gate | A record that survives a revert (our `cards/` are tracked files, never deleted); a check between "ran" and "counted" (every number in a card names the command or file it came from) |
| **ckorhonen/claude-skills autoresearch** [S] | Principles: clarify the goal, write each hypothesis down before testing, one hypothesis per experiment, repeated trials, log failures | Pre-registration in the card before the run; repeats as a default |
| **Orchestra-Research/AI-Research-SKILLs** [F] | 98 skills; its autoresearch skill has an inner optimisation loop and an outer synthesis loop, with a findings file and research log; entries tagged by origin: user, AI-suggested, AI-executed, user-revised | The origin tags, so the researcher can see which decisions were theirs |
| **K-Dense scientific-agent-skills** [F] | Knowledge packs (hypothesis generation, literature review, critical thinking) rather than a loop; hypotheses labelled as candidates; citations pinned to lines | Referenced from SKILL.md for formulating hypotheses and checking novelty (`.agent/skills/hypothesis-generation`, `literature-review`); "candidate" labelling |
| **SakanaAI/AI-Scientist-v2** [F] | Best-first tree search over experiments; ideation, experiment with debug attempts, write-up; warns that generated code runs unsandboxed | Dead branches stay visible: abandoned cards are kept with `status: abandoned` (a `parent` field was dropped to keep cards simple) |
| **SamuelSchmidgall/AgentLaboratory** [F] | Literature review, experiments, report; `copilot-mode`; checkpoints saved and resumable | Checkpoint per stage: a cycle ends in a LOG entry, and the next session resumes from LOG, INBOX and the cards |
| **HKUDS/AI-Researcher** [F] | End-to-end pipeline with a capped refine loop, in Docker; claims no human intervention is needed | An explicit iteration cap (not adopted). Its no-human claim is the opposite of what this project needs |

## Provenance work (snippets only)
EviBound (a claim passes only with a queryable run id, required artifacts and a finished status); VeriLoop (claims registered before the run, deterministic gate, waivers only tamper-evident if the registry is anchored in git); RECLAIM (a grader traces each reported number to the command that produced it and catches stale result files); a survey arguing that experiment trackers show a run can be repeated, not that the config matches what the agent reported. Taken: predictions written in the card before the run, every number tied to the command or file that produced it, and git as the anchor for the cards.

## Failure modes reported for research agents (what the guardrails are for)
- Independent evaluation of AI Scientist v1 (arXiv 2502.14297, [F]): many experiments failed on coding errors; some papers contained hallucinated numerical results; known ideas were judged novel.
- Luo et al. (arXiv 2509.08713, [F]): four failure modes in open-source AI-scientist systems, namely poor benchmark choice, data leakage, metric misuse and post-hoc selection; reading the logs and code caught them far better than reading the final paper. This is why a card lists its commands and saves its scripts.
- Memorising the evaluation, tampering with the evaluator, and much higher hacking rates on open-ended research pipelines than on narrow tasks (arXiv 2607.18064, 2603.11337, 2609.28614, snippets only, unverified by me). Answer here: everything outside `autoresearch/` is frozen, including the evaluator and metric definitions.

## What none of them cover
They all assume the *thing being studied* is stable, or that it is the agent's code. None handles a research agent swapping out a component of an existing system under study (a mock, a simulation, a re-implementation) and the resulting change in what a result is about. That is the gap the frozen paths and the "declare the substitute and show equivalence" rule address.
