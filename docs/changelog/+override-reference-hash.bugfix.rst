An ``-x``/``TOX_OVERRIDE`` value read through an INI ``{[section]key}`` reference now keeps its ``#`` text, such as a
``#sha256=`` pin or ``#subdirectory=`` fragment, and its factor-like text, as it already did in the overridden section.
That path no longer unescapes the override, so a ``\#`` escape added to work around the old stripping now stays in the
value; drop it. A ``deps`` override that ends a line with ``\`` now fails there with ``a requirement substitution cannot
end a line with a backslash``.
