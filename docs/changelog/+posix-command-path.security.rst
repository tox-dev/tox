On POSIX, keep a colon in the command's working directory intact when searching relative or empty ``PATH`` entries.
Previously, tox could run a program from a directory outside the search path.
