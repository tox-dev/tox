When a ``dependency_groups`` entry names the project itself with an extra, such as ``demo-pkg[test]``, and that extra
is missing, the error now points to ``[project.optional-dependencies]`` instead of the dependency groups. When the
project marks ``optional-dependencies`` as ``dynamic``, as setuptools projects that read extras from a file do, the
error says that tox reads these extras from ``pyproject.toml`` only and suggests listing the extra there or using
``extras``.
