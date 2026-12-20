tox now rejects negative values and NaN for ``suicide_timeout``, ``interrupt_timeout`` and ``terminate_timeout`` before
running a command. Set a timeout to zero to skip the wait.
