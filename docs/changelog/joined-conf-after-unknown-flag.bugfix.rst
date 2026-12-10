Stop importing the current directory's ``toxfile.py`` when ``-c`` is joined behind an unknown short option, as in ``tox
run -lc ../project/tox.ini``; tox now rejects the command line without loading any inline plugin. A joined value that
does not look like a path, such as ``-zcommit``, still reaches the inline plugin's option.
