Stop printing the input text of an error raised while tox resolves an INI substitution, reads the user configuration
file, or shows a value in ``tox config``. A decoding or encoding error now reports the codec, the position and the
character at fault, and an INI parse error in the user configuration file reports the line number, so a secret in that
text no longer reaches the output.
