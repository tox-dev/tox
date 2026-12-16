Ignore spaces around an override key, such as ``-x "testenv.deps = pytest"`` or the space after ``;`` in
``TOX_OVERRIDE=testenv.deps=pytest; testenv.pass_env=FOO``, instead of silently ignoring the override.
