An INI value continued with ``\`` onto factor-conditional lines, such as a command or a ``set_env`` entry, no longer
keeps that ``\`` in an environment where none of those lines apply. Commands no longer get a stray ``\`` argument.
