Refuse an undeclared ``-e`` environment whose name carries a patch version, such as ``py3.12.1``. ``base_python`` cannot
read a patch level from a name, so the environment ran on the configured ``base_python`` or the interpreter tox runs
under.
