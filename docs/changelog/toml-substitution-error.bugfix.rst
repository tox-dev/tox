Report an invalid TOML substitution, such as ``{glob:}`` or a ``replace = "if"`` table without a ``condition``, as a
configuration error naming the key; tox used to fail with an internal error and a traceback, while the INI form already
reported the key.
