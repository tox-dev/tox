Create the virtual environment in a recreated environment directory that replaced a symlink, instead of in the link's
old target, when tox looked up the environment's interpreter before recreating it: ``package = "wheel"`` with the
default ``wheel_build_env``, provisioning through ``requires``, and ``tox devenv -r``. Provisioning also no longer
creates its ``file.lock`` in the link's target.
