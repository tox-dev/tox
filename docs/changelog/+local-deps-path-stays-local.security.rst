Keep the leading ``./`` (``.\`` on Windows) on a local ``deps`` path whose normalized form does not start with a plain
folder name, such as one that ends in an environment marker or a ``name @ url`` reference. pip then reads it as a path
instead of looking the name up on the package index.
