Read ``TOX_PARALLEL`` and the user config ``parallel`` key the way ``-p`` reads its value when running ``tox`` without
a subcommand, as ``tox p`` does. ``auto``, ``all`` and a positive number now run the environments in parallel, and a
negative or non numeric value now fails with a usage error. Before, ``auto`` and ``all`` were ignored with a warning,
other non numeric values were ignored with a warning, and a negative value crashed with a ``max_workers`` traceback.
