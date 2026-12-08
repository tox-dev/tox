A requested ``pyproject.toml`` ``optional-dependencies`` entry written as a string, such as ``docs = "sphinx"``, now
fails ``dependency_groups`` resolution with an error naming the field; before, tox installed each letter of the string
as a dependency.
