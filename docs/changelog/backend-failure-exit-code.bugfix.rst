A packaging backend failure without a non-zero error code now fails its environment with exit code 1. A backend exiting
with ``0`` used to mark the environment ``OK`` and pass the run, and an invalid response (a non-list from
``get_requires_for_build_sdist``) passed the run when only that environment ran.
