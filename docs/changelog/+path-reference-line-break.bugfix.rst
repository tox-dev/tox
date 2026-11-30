A line break within a path reference such as ``{change_dir}``, or within one entry of a referenced list, no longer
splits it into several ``deps`` or ``constraints`` entries or INI command arguments. tox refuses the value in a
requirement entry, including a TOML ``{ replace = "ref", env = "...", key = "..." }`` table, and replaces the line break
with a space in a command argument.
