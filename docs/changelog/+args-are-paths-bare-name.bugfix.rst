Keep a ``./`` prefix when :ref:`args_are_paths` rewrites a path such as ``.`` or ``../billing`` to a bare name, so ``pip
install .`` run from a subfolder installs that folder instead of a same-named package from the index.
