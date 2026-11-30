Reject a pip option that a partial ``constraints`` substitution adds inside quotes, after a backslash, or after a tab.
tox now checks the value the way pip reads it, behind ``-c``.
