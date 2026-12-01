Plain ``tox`` now reads ``TOX_PARALLEL`` and the user config ``parallel`` key the way ``tox p`` does: ``auto``, ``all``
or a number runs the environments in parallel, and any other value, including an empty one, is a usage error. Before,
``auto`` and ``all`` were ignored with a warning and a negative value crashed with a traceback. If you export
``TOX_PARALLEL`` only for ``tox p``, unset it for plain ``tox`` to keep it sequential; ``tox -i`` refuses to run in
parallel.
