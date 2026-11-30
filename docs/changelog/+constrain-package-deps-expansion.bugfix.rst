With ``constrain_package_deps``, fail the run when the generated ``constraints.txt`` holds ``${NAME}`` and ``NAME`` is
set, instead of letting pip expand text that tox kept literal and put that variable's value, such as a token, into a
request URL or its error output.
