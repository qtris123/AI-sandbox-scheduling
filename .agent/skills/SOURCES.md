# Third-party skills in this folder

Fetched 2026-11-27 straight from GitHub (shallow sparse clone, no installer run). Each folder is an unmodified copy.
They are instructions plus helper scripts written by others: read a skill's `SKILL.md` before relying on it.

| Skill | Source | Commit | Notes |
| --- | --- | --- | --- |
| `literature-review` | https://github.com/K-Dense-AI/scientific-agent-skills/tree/main/skills/literature-review | c21d13b | 12 files. Scripts call doi.org and api.crossref.org (citation checks) and, only with an `OPENROUTER_API_KEY`, openrouter.ai (AI schematics). PDF export needs Pandoc and XeLaTeX. |
| `hypothesis-generation` | https://github.com/K-Dense-AI/scientific-agent-skills/tree/main/skills/hypothesis-generation | c21d13b | 27 files. Its scripts say they are local-only, standard-library Python, no network. |
| `containers-internals` | https://github.com/mohitmishra786/low-level-dev-skills/tree/main/skills/virtualization/containers-internals | 18f2951 | One `SKILL.md`: namespaces, cgroups v2, overlayfs, runc, seccomp. Relevant to how tidelet runs sandboxes. |
