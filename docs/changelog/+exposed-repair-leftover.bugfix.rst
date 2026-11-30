When tox repairs a work directory that other accounts could write, it now removes their write access from the
environment directories inside it before emptying them. If anything remains, tox stops with an error and repeats the
repair on each later run until the directory is empty. Before, a file added during the removal stayed in place and the
environment created next used it, while tox reported the directory emptied.
