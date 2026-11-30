On Windows, tox now looks up a command given by bare name only in the ``PATH`` entries, no longer in the directory tox
was started from, and does not start a bare name that ``PATH`` lacks. Write a script next to the configuration as
``{tox_root}{/}make.bat`` instead of ``make.bat``.
