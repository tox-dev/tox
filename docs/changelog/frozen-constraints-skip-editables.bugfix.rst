With :ref:`use_frozen_constraints`, tox omits editable installs such as ``-e ../lib`` from the generated constraints
file. pip can now install package dependencies without raising ``Editable requirements are not allowed as constraints``.
