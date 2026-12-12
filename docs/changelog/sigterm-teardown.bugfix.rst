Tear the run down on ``SIGTERM`` as on :kbd:`Ctrl-C`, as tox 3 did: tox stops the running commands instead of leaving
them running after it exits, runs :ref:`commands_post` when :ref:`interrupt_post_commands` is set, and prints the report
and writes ``--result-json``. A second ``SIGTERM`` or :kbd:`Ctrl-C` forces a full stop.
