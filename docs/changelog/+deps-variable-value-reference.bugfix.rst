Expand the ``${NAME}`` references of a :ref:`deps` entry or requirements file line in one pass, so a ``${OTHER}`` inside
a variable's value stays literal. Before, tox expanded it when the same line also referenced ``OTHER``, which could move
a masked credential from a URL's user part into an unmasked part of the logged command.
