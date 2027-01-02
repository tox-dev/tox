``--force-dep`` no longer stops tox with ``KeyError: 'deps'`` when a selected environment uses a runner without
:ref:`deps`. :PEP:`723` script environments now install the forced version of a dependency the script lists; other such
runners, for example ``uv-venv-lock-runner`` of tox-uv, ignore the option.
