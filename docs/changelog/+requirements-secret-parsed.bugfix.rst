Mask a value that a requirements file expands from a secret-named ``${VAR}`` even when the requirements parser strips,
splits or unquotes it, such as a token stored with a trailing line break or in quotes. The install cache and the
``recreate env because`` warning held such a value in clear. tox recreates an existing environment with deps once to
replace a cache written by an older version, without showing its content.
