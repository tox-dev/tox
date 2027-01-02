``--no-provision`` JSON output now records the highest lower bound of all ``tox`` requirements, including
``min_version`` and uppercase names, as ``minversion``; it used to read only the first ``tox`` entry.
