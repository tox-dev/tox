Read the generated ``constraints.txt`` of :ref:`constrain_package_deps` back as UTF-8, the encoding tox writes it in, so
non-ASCII constraints no longer fail with ``UnicodeDecodeError`` under other locale encodings.
