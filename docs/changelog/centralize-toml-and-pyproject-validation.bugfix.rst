Centralize TOML and ``pyproject.toml`` field validation so bare ``list``/``dict`` and ``bool``-as-``int`` checks,
TOML replacement directive fields, ``env``/``env_base``/``legacy_tox_ini`` config-source fields, and ``pyproject.toml``
tables read by static extras and dependency-group resolution report handled configuration or environment errors instead
of tracebacks or silently coerced values.
