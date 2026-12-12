Changing :ref:`pip_pre` now recreates the environment, as adding ``--pre`` to :ref:`deps` already did; before, tox kept
the environment and its final releases, as pip leaves an already satisfied requirement alone.
