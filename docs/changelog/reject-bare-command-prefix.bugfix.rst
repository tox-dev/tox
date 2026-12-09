A command that is only a ``-`` or ``!`` prefix, such as ``commands = -`` or ``tox exec -- -``, now fails as a
configuration error instead of crashing the run with a traceback.
