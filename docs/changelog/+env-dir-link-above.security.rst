Refuse a symlink or Windows junction at a directory leading to :ref:`env_dir`, :ref:`env_tmp_dir`, :ref:`env_log_dir` or
:ref:`meta_dir` inside the project. With ``env_log_dir = "{tox_root}/logs/{env_name}"`` and a committed ``logs`` link,
``tox run`` emptied ``<link target>/<env name>`` and wrote its logs there; it now fails with ``is a link where this
environment should keep its files`` and leaves the target alone.
