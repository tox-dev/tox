Report a package's ``pyproject.toml`` that is not valid TOML, or whose ``build-system`` table is malformed (not a table,
``requires`` not a list of valid requirements, ``build-backend`` not a string, ``backend-path`` outside the project), as
an environment failure naming the file, instead of an internal error and a second traceback from cleaning up a build
backend that never started.
