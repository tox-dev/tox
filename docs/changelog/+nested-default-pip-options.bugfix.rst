Reject a substitution nested in another substitution's default, such as ``{env:OPTS:--trusted-host host:{env:PORT}}``,
when its value adds pip options or a line to ``deps`` or ``constraints``, or an entry to an INI list, set or dictionary,
as tox already did for the same text written without the outer default.
