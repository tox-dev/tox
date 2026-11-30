Stop quoting the input text in a decoding or encoding error raised while tox resolves an INI substitution, reads the
user configuration file, or shows a value in ``tox config``, and in a parse error of the user configuration file. These
errors now report the codec, the position and the character at fault, or the line number, so a secret in that text no
longer reaches the output.
