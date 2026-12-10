Stop importing the current directory's ``toxfile.py`` when ``-c`` is joined behind an unknown short option, as in ``tox
run -lc ../project/tox.ini``; tox now rejects the command line without loading any inline plugin. Text after the unknown
option that does not start with ``-c`` and a path, such as ``-zcache`` or ``-zsrc/c/file``, still reaches the inline
plugin's option.
