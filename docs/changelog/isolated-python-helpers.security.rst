tox ignores the project directory and ``PYTHONPATH`` when listing installed packages with the default
:ref:`list_dependencies_command`, probing an interpreter for :ref:`virtualenv_spec`, or running its virtualenv.
The bootstrap installs virtualenv through its own Python, so long work directory paths work with shell metacharacters.
