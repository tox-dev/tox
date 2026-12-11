Refuse a ``base_python`` entry that only starts like a version specifier, such as ``cpython==x``, with an error instead
of an internal error traceback. Interpreter discovery parses every entry as a specifier and raises on a broken one, as
the version file check already guards against; a ``default_base_python`` entry is covered too.
