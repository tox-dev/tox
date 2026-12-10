Honor :ref:`recreate` on the provisioning environment (``[testenv:.tox]`` or ``env.".tox"``). Only ``--recreate``
recreated it before, so ``recreate = true`` reused an existing provisioning environment. ``--no-recreate-provision``
still keeps it. An explicit ``recreate = false`` on the provisioning environment now wins over ``--recreate``, as it
does for other environments.
