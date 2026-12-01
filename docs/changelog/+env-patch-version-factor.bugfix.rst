Read a dotted patch version after an interpreter name, such as ``py3.12.1`` or ``cpython-3.12.1``, from an environment
name, and refuse an undeclared ``-e`` environment whose Python version tox cannot read, such as ``py3121``, ``3.12.1``
or ``3``, instead of running it on the fallback interpreter.
