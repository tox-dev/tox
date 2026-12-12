A tox run from the commands of a tox environment, such as ``tox -c sub`` in a monorepo, now uses the work directory of
the project it runs, instead of the outer run's ``.tox``. tox sets ``TOX_WORK_DIR`` for the commands it runs, and the
inner tox read that as its ``--workdir``: it built its environments next to the outer ones, and when an environment name
matched, recreated the environment the outer command was running from. A ``TOX_WORK_DIR`` set outside tox still applies.
