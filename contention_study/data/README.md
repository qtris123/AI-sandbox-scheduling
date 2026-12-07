# Raw data

One folder per experiment (`E00/`, `E01/`, ...). Files are named `<date>_<tag>.jsonl`, with a `<date>_<tag>.meta.json` beside each holding the configuration
(vCPU set, tools, repetitions, seed, script version) and the machine state before and after (power source, power plan, drift-probe result).
Never edit a raw file; fix mistakes in the analysis script and re-run it. Earlier runs live in `../../harness/results/` (do not move them).
