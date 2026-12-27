Ignore environments whose runner is missing when choosing the exit code. ``tox run`` and ``tox exec`` return the code of
the only environment that ran, and a run fails when every other environment is skipped or no environment is available.
