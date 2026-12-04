Report invalid ``pyproject.toml`` files, duplicate normalized dependency group names, and non-string ``include-group``
entries as ``Fail`` errors when resolving PEP 735 dependency groups, and normalize group names passed directly to
``dependency_groups.resolve``.
