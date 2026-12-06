Apply a ``commands`` override (``-x env_run_base.commands=...`` or ``+=``) to a TOML environment that pulls those
commands in with ``{ replace = "ref", ..., extend = true }``, instead of failing with "value of type 'str' is not list".
