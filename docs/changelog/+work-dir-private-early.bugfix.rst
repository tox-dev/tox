Create the work directory with owner-only access on POSIX also when tox creates it before any environment setup: for a
``--result-json`` file of a run that skips every environment, a ``tox config -o`` file, the ``virtualenv_spec``
bootstrap, or ``recreate_commands``. Under a permissive umask these left it group-writable.
