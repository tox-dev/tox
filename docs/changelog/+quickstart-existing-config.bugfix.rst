Refuse to run ``tox quickstart`` in a folder whose ``tox.toml``, ``pyproject.toml`` or ``setup.cfg`` already configures
tox, as the new ``tox.ini`` would take precedence and hide that configuration.
