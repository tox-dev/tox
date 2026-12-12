With :ref:`interrupt_post_commands` enabled, tox now waits for :ref:`commands_post` to finish after Ctrl-C. Previously,
tox could stop cleanup after a second, mark the environment as skipped and omit its result from ``--result-json``.
