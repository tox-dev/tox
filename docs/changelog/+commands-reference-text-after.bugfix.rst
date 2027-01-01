In INI ``commands``, a section reference followed by a blank and text, such as ``{[testenv:x]commands} --flag``, runs
every referenced line as its own command again and adds the text to the last one, as tox 3 and tox 4.64.7 did. Since
4.64.8 tox joined the lines into one command, so a test run after ``pip --version`` was skipped while the environment
still succeeded. This applies to any multi-line reference, such as a list of options kept in another section.
