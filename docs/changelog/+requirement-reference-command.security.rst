An unquoted reference to ``deps``, ``constraints`` or ``requires`` in an INI command now passes each requirement as one
argument and leaves out comments. An environment marker or a comment in a substituted requirement can no longer add
arguments or pip options to the command.
