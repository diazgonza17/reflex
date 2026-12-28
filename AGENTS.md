# Reflex

Read README.md for the JSON interface. Run the two offline tests there before changing the engine. Keep project-specific prompts, data, credentials, outputs and decisions outside this repository. Do not infer execution approval from a plan or a favorable signal. Invoke this checkout by path with isolated Python, never an unrelated global command.

For runtime changes also run runtime/test_capture.py, runtime/test_trial.py, runtime/test_launch.py, runtime/test_run_tests.py and runtime/test_suite.py. Consumers pin capture, trial, probe, quota and client by content, so add new modules instead of editing those. The optional Windows probe requires a trusted Codex executable and TCP connectivity. Keep live model runs separate from diagnostics.

For onboarding, sharing evidence or changing evaluation criteria, read [TEAM.md](TEAM.md). Keep author and reviewer responsibilities separate.
