Running ``tox -c sub`` from a tox command now uses the subproject's work directory. Previously, if both projects used
the same environment name, the nested run could delete the environment that launched it.
