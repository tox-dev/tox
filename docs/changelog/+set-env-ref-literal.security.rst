Keep the value of a TOML ``{ replace = "ref", env = ..., key = ... }`` table in :ref:`set_env` as tox resolved it in
the referenced environment, so a file name, positional argument or factor override in it is not substituted a second
time, and a line break in it does not add variables to an environment that includes this ``set_env``.
