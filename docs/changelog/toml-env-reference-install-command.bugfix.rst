Use the :ref:`pip_pre` of the environment that runs the install when a TOML ``install_command`` references the command
of another environment, and put ``--pre`` at ``{opts}``. Overriding ``install_command`` with
``{[env.NAME]install_command}`` no longer passes ``{packages}`` to pip as a literal argument. In TOML and INI, a
reference to the default command of a plugin that writes the slots as plain strings fills them too.
