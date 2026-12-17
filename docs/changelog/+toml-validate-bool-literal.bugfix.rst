Match configuration choices by both type and value. For example, a plugin that requires ``Literal[1]`` now rejects TOML
``true`` and ``1.0``. The TOML loader also rejects booleans in lists and tables of numbers.
