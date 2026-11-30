With :ref:`constrain_package_deps`, fail the environment when a line tox writes to ``{env_dir}/constraints.txt`` would
contain a line break or end in a backslash, and write that file as UTF-8. Such a line, for example from a variable
expanded in a referenced requirements file or from a direct URL in ``pip freeze`` output, could add a pip option such as
``--index-url`` to the package dependency install.
