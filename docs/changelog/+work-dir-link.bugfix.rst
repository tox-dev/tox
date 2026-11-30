Refuse a symlink or Windows junction at the work directory, or between it and :ref:`tox_root`, that leads to a
directory tox did not create, instead of emptying ``<link target>/<env name>`` on ``tox run -r`` and building the
environment there. A link to an empty directory, or to one holding the ``CACHEDIR.TAG`` file tox writes, keeps working.
