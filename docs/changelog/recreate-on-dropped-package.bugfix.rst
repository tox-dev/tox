Recreate the environment when :ref:`package` changes to ``deps-only`` or ``skip``, or when you turn on
:ref:`skip_install`, after tox installed the package. The old copy stayed importable, so tests could run against
outdated code.
