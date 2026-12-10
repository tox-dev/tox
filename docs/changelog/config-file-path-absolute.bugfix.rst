Make ``{config_file_path}`` absolute. After a relative ``-c``, ``TOX_CONFIG_FILE`` or ``--root``, such as ``tox -c
demo/tox.ini`` from the parent directory, it held the path as typed, which commands running in :ref:`change_dir` could
not find.
