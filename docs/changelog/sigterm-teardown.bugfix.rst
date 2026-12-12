On Unix, sending ``SIGTERM`` to tox now stops running commands and writes the report, including ``--result-json`` if
requested. As with Ctrl-C, set :ref:`interrupt_post_commands` to run :ref:`commands_post` during cleanup. A second
interrupt stops cleanup too.
