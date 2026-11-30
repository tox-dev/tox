Refuse a symlink or Windows junction at the work directory, or between it and :ref:`tox_root`, that leads to a directory
tox did not create, instead of emptying ``<link target>/<env name>`` on ``tox run -r`` and building the environment
there. A link to an empty directory, to one holding the ``CACHEDIR.TAG`` file tox writes, or to a work directory of a
tox older than 4.39 keeps working.
