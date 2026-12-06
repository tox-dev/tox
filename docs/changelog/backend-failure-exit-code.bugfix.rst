A packaging backend that returns an invalid response (for example a non-list from ``get_requires_for_build_sdist``) now
fails the run with exit code 1; a single environment previously reported ``FAIL code None`` and exited 0.
