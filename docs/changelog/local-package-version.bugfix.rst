tox now checks a version constraint on the local project when installing it. A project at version 1.0 that requires
``demo>=2`` and is itself named ``demo`` fails installation. A compatible self-reference still resolves offline.
