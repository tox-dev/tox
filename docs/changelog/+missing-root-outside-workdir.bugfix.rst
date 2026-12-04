Accept a ``--root`` directory that does not exist when the work directory lives outside it, instead of failing with
``FileNotFoundError``. Its nearest existing parent stands in for the project when tox checks who can change the work
directory.
