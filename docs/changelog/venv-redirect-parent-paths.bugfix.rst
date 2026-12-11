Normalize paths containing ``..`` when writing, retracting, releasing, and checking ownership of the :PEP:`832`
``.venv`` redirect file, so environments configured outside the project root (such as ``work_dir = "../.tox"`` or
``tox devenv ../venv``) record an absolute path and remain recognized by tox.
