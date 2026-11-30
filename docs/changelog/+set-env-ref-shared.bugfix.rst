A TOML ``set_env`` written as a ``{ replace = "ref", env = ..., key = "set_env" }`` table now gets its own copy of the
referenced environment's variables, with its values and environment file names resolved in the referenced environment.
The two environments no longer share ``TOX_ENV_NAME``, and an environment that includes the referring one with
``"{[env.name]set_env}"`` keeps a line break in a value as part of that value instead of reading it as a new variable.
