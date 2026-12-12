Install the checkout itself when its directory name ends in brackets and ``deps`` includes ``-e {tox_root}`` or the
environment uses ``package = editable-legacy``. Extras after ``{tox_root}`` still select optional dependencies.
