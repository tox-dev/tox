When a dependency group references a missing extra of the project itself, tox names the
``[project.optional-dependencies]`` table and the file it checked. If the build backend supplies extras dynamically, the
error explains why the group cannot expand them.
