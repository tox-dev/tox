Report an ``env`` key in ``tox.toml`` or ``pyproject.toml`` that is neither a table nor a list of names as a
configuration error, instead of crashing with a ``TypeError`` or, for a string such as ``"abc"``, defining one
environment per character.
