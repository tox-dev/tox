Skip a blank entry between commas in ``-e`` and ``env_list`` (``-e "a, "``, ``env_list = a, , b``), as tox already does
for an empty one, instead of failing on an environment with no name.
