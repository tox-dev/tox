A ``{[section]key}`` reference in ``tox.ini`` now finds a setting under any of its names, so ``{[testenv]setenv}`` reads
a ``set_env`` setting instead of failing with ``invalid line``.
