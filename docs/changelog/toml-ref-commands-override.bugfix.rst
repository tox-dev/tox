Apply a ``commands`` override (``-x env_run_base.commands=...`` or ``+=``) to a TOML environment that pulls those
commands in with ``{ replace = "ref", of = [...] }``, instead of failing with "value of type 'str' is not list". The
override substitutes and splits as it does for an environment that inherits the commands directly, so ``{posargs}``
gives one argument per word.
