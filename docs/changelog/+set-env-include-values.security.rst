Pass each value of another environment's ``set_env`` to an environment that includes it as the other environment holds
it, so a value read from an environment file stays one variable even when it contains a Unicode line separator or
another control separator. ``set_env`` lines now end only at LF, CRLF or CR, so a Unicode line separator or another
control separator inside a line is part of the value.
