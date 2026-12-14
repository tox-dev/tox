Accept environment names that are not factor expressions, such as ``c++``, in ``tox.toml`` tables and ``tox.ini``
sections. tox used to fail on every command, with a traceback for ``tox.ini``, when one of these environments was
defined.
