The TOML configuration schema accepts a replacement table on every key, and on every value of a table key such as
``labels``, whose type matches what that replacement yields, so editors and ``validate-pyproject`` no longer reject a
conditional ``runner``: ``ref`` and ``if`` (with branches of the key's type) on any key, ``env`` and ``glob`` on string
and number keys, and ``posargs`` and ``glob`` with ``extend = true`` on string list keys. ``set_env`` also accepts a
string, a list of tables, and a table value with a ``marker``.
