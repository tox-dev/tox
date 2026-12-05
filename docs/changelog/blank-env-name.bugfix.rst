Reject an environment name made only of whitespace, such as ``" "`` in a TOML ``env_list``, as tox already does for an
empty one, instead of creating and running an environment whose name is a run of spaces.
