Detect a CI vendor flag that is set to ``True``, such as the ``TF_BUILD=True`` the Azure Pipelines agent exports, so
``--list-dependencies`` and ``--parallel-no-spinner`` keep their documented defaults of listing dependencies and
disabling the spinner when running in CI.
