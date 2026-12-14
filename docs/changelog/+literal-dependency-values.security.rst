Keep ``${NAME}`` literal in paths, positional arguments and file names matched by globs in :ref:`deps` and
:ref:`constraints`. A path such as ``{work_dir}`` could otherwise cause tox to print the value of an installer
environment variable in the install command.
