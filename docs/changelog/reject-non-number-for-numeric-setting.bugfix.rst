Reject ``true``, ``false`` and a number with a fraction where a TOML setting declares an integer, and ``true`` or
``false`` where it declares a float, instead of silently using them as numbers: the same value in an INI file already
fails to load.
