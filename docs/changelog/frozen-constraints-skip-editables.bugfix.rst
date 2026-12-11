``use_frozen_constraints`` no longer copies the ``-e`` lines of ``pip freeze`` into ``{env_dir}/constraints.txt``. pip
refuses that file with ``Editable requirements are not allowed as constraints``, so ``install_package_deps`` failed when
``deps`` held an editable such as ``-e ../lib``, or once an ``editable-legacy`` package was installed. Editables are now
left out, as they already are when ``use_frozen_constraints`` is off.
