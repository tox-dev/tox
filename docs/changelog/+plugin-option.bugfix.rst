Stop with exit code 2 when ``--no-provision``, ``-x``, ``--workdir``, ``--discover``, ``--skip-env-install`` or
``--runner`` follows an option tox does not know. While the plugin in ``requires`` that defines that option is not
provisioned, a value meant for it was obeyed as a tox option, so it could replace the provisioned requirements, skip
their install or overwrite a file. ``-c``, ``--conf`` and ``--root`` after an unknown option are now also caught when
abbreviated, joined with their value or inside a cluster of flags, such as ``-cPATH`` or ``-vcPATH``.
