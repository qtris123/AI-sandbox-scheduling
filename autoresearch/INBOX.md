# INBOX

The agent adds items; you answer inline and close them (`- [x]`, then `ANSWER: ...`). The agent never acts on an open item and never reads silence as yes.

- [x] I-001 Confirm or correct `RESEARCH.md` (it is a DRAFT). Until then agents do read-only work. Most interpretation risk: beliefs 3, 5 and 10.
  ANSWER (2026-12-12, ticked by Claude on your instruction): all 12 beliefs are ticked and corrected in `RESEARCH.md`. The DRAFT banner has since been removed from `RESEARCH.md` (corrected 2026-12-12).
- [x] I-002 Create the lab worktree (commands under "Lab setup" in `.claude/skills/governed-autoresearch/SKILL.md`) and point the agent at it.
  ANSWER (2026-12-12): no worktree. The agent works directly in the current folder on `main` and commits and pushes every change (see "Commit and push every change" in `.claude/skills/governed-autoresearch/SKILL.md`).
- [x] I-003 What LLM access and budget may real-agent runs use: an API key with a spend limit, your Claude Code subscription, or an open model on a cluster GPU? Until answered, agents plan without spending.
  ANSWER (2026-12-12): the budget is $20 per autoresearch session, covering the agent's own model use and subagents. Experiments will run on synthetic traces and make no API calls, so no LLM access is needed now. A real-agent run would be a new ask-first item.
- [x] I-005 Before the first autoresearch run, commit and push the current state of the repo. It is in sync with GitHub, but these are untracked: `autoresearch/`, `docs/autoresearch-existing-tools.md`, `docs/paper/DeltaBox.pdf`.
  ANSWER (2026-12-12): committed and pushed in cffb971, 8c4cade and c1d100f. `main` is in sync with `origin/main`.
- [ ] I-004 Belief 5 (the rootless runtime behaves like containerd's) is untested. Approve a small side-by-side check on the laptop, or say it is not needed.
