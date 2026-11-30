In INI commands, a substitution that follows another one on its line with only blanks between them, as in ``python
check.py {posargs} {env:FILES}``, now joins the lines of its value into that command as arguments. A line break in such
a value no longer starts another command. The same applies to a section reference, so ``{env:WRAPPER} {[base]commands}``
now runs as one command; ``{[base]commands} {posargs}`` still runs one command per referenced line.
