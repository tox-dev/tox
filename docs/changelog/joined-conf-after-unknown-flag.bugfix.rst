Stop importing the current directory's ``toxfile.py`` when ``-c`` follows an unknown short option in the same word, as
in ``tox run -lc ../project/tox.ini``; tox now rejects the command line without loading any inline plugin. Other text
after the unknown option, such as ``-zcache`` or ``-zsrc/c/file``, still reaches the inline plugin's option. A plugin
option value that reads as a ``-c`` selector, such as ``-zc.`` or ``-zc`` followed by a positional argument, is now
rejected; pass it as ``-z c`` or ``-z=c``.
