A ``commands`` override now reaches a TOML environment that pulls ``env_run_base.commands`` in with a ``ref``, instead
of failing with "value of type 'str' is not list".
