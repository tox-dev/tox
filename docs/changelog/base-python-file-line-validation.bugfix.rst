``base_python_file`` now refuses a version line that only starts like a version, such as ``python3-config``,
``3.12-dev`` or a long number. tox used to start a program of that name during interpreter discovery, or print the line
in its error. A suffix after the version must name a common CPU architecture or the machine tox runs on. A line that
looks like a broken version specifier, such as ``cpython==x``, now gets the same error instead of an internal error
traceback that prints the line.
