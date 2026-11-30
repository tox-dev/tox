An ``-x``/``TOX_OVERRIDE`` value read through an INI ``{[section]key}`` reference now keeps its ``#`` text, such as a
``#sha256=`` pin or ``#subdirectory=`` fragment, and its factor-like text, as it already did in the overridden section.
