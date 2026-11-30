Keep positional arguments, ``{glob:PATTERN}`` matches and ``TOX_FACTOR_<label>`` overrides literal when a :ref:`set_env`
value, a TOML key reference default or a ``{factor:label:DEFAULT}`` fallback joins them with a host variable that is
set, so a ``{...}`` or ``[]`` in them is no longer substituted when the value is read.
