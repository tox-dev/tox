On Windows, :ref:`set_env` now keeps the virtual environment's binary directory first on ``PATH`` for any spelling of
the variable name. With ``Path`` or ``path``, a script could pick up ``python`` or ``pip`` from outside the environment.
Setting ``PATH`` to an empty string now leaves only the environment directory on the search path on every platform.
