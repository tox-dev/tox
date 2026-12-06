A TOML ``posargs`` replacement whose ``default`` is not a list now fails to load with a type error, instead of splitting
a string into characters or using a table's keys. A ``glob`` replacement with ``extend = true`` now rejects a table
``default`` instead of using its keys as arguments, and keeps taking a string ``default`` as one argument.
