Append to :ref:`env_list` and :ref:`depends` with a ``+=`` override, as for other lists, instead of failing with "Only
able to append to lists, sets and dicts": ``-x env_list+=lint`` in a ``tox.toml`` project, ``-x tox.env_list+=lint`` in
a ``tox.ini`` one.
