Keep the program name bare when positional arguments supplying a whole command start with the ``-`` or ``!`` exit code
prefix, as in ``tox exec -- - python``; a file of that name in the directory tox was started from replaced it.
