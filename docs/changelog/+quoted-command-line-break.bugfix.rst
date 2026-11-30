Keep a substitution within its quoted argument when that argument continues on the next line of ``install_command`` or
``list_dependencies_command``. tox ended the quote at the line break, so a quote in the value closed the argument and
the rest of the value reached the command as extra arguments.
