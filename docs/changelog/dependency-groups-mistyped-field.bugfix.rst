Report a ``pyproject.toml`` ``[project]`` ``name`` or requested ``optional-dependencies`` entry of the wrong shape as an
error naming the field when resolving ``dependency_groups``, instead of installing each letter of a string such as
``docs = "sphinx"`` as a dependency, or crashing with an internal error.
