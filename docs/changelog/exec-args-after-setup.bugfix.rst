Make ``tox exec`` rewrite relative path arguments after environment setup, as ``tox run`` does for ``{posargs}``, so a
symlink that setup replaces at :ref:`change_dir` no longer sends the command to a different file.
