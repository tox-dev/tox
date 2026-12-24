In INI ``commands``, a reference followed by text, such as ``{[testenv:x]commands} --flag``, runs every referenced
command again and adds the text to the last one. Since 4.64.8 tox joined them into one command, so a test run after
``pip --version`` was skipped while the environment still succeeded.
