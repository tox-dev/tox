When tox repairs a work directory that other accounts could write, it now removes their write access from the
environment directories inside it before emptying them, and stops with an error if anything remains. Before, a file
added during the removal stayed in place and the environment created next used it, while tox reported the directory
emptied.
