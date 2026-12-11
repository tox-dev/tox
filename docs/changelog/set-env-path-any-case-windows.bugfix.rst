On Windows, keep the environment's binary directory first on ``PATH`` when :ref:`set_env` spells the variable ``Path``
or ``path``. Windows treats these as the same variable as ``PATH``, but tox handed both spellings to commands, so they
saw the ``set_env`` value without the binary directory and ran ``python`` or ``pip`` from outside the environment.
