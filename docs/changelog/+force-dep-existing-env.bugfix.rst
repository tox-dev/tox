``--force-dep`` now reaches the :ref:`deps` of an existing environment: tox recreates it when you add, change or drop a
forced requirement, instead of keeping the versions it installed before. If you drop ``--force-dep`` right after
upgrading from a version that did not record it, run with ``-r`` once.
