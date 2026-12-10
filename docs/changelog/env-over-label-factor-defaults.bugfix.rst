An explicit ``-e`` now selects the environments it names when ``TOX_LABELS`` or ``TOX_FACTORS`` is set, or the user
configuration file sets ``labels`` or ``factors``; tox used to run the label or factor selection instead.
