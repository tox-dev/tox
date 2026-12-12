tox now resolves a relative :ref:`base_python` path with a directory part, such as ``tools/python``, against
:ref:`tox_root`. With ``tox -c path/to/tox.toml`` started elsewhere, it no longer fails to find the interpreter or runs
a file of the same name in the start directory.
