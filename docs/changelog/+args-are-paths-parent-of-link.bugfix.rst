On POSIX, :ref:`args_are_paths` now follows a directory link before applying a ``..`` after it, so ``current/../a.py``
names the file next to the link's target, as it does without tox, not the one next to the link.
