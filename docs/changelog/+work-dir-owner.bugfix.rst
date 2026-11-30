Refuse a work directory that an account which cannot change the project can change, such as one another account created
in ``/tmp``, before tox creates, cleans or runs an environment in it. Earlier releases checked it only when staging a
built package, so environments without a package, the provisioning environment and the ``virtualenv_spec`` bootstrap ran
code from it.
