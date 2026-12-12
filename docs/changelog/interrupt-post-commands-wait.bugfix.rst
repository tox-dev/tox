A single :kbd:`Ctrl-C` with :ref:`interrupt_post_commands` set now lets :ref:`commands_post` finish. tox stopped those
commands itself when they ran longer than about a second, and reported the interrupted environment as skipped and left
its result out of ``--result-json``.
