A ``{[testenv:NAME]key}`` reference in ``tox.ini`` spelled differently from ``[testenv:NAME]`` now reads that section's
text and resolves it in the referencing environment, as a reference spelled the same way already did. With
``[testenv:build]`` setting ``envdir = {toxworkdir}/{env_name}-venv``, ``env_dir = {[testenv:build]env_dir}`` in
``[testenv:test]`` now gives ``.tox/test-venv`` instead of ``.tox/build-venv``.
