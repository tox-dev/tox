A ``-r``, ``-c`` or ``constraints`` value written as a ``scheme://`` URL with a scheme other than ``http``, ``https`` or
``file`` now fails with an ``unsupported URL scheme`` error. Before, tox read it as a local path, and the error printed
the value of a secret-named variable unmasked.
