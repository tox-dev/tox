Keep a leading ``!`` supplied by a substitution (such as ``{env:...}`` or ``{posargs}``) as the program name instead of
inverting the command exit code, matching how a substituted ``-`` is already handled in INI commands. In TOML command
lists, a substituted leading ``-`` or ``!`` is likewise kept as the program name. Only a prefix written in the
configuration alters the exit code.
