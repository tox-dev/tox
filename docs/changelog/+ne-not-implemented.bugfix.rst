``Command``, ``EnvList``, ``ConfigDefinition``, and ``CliEnv`` now delegate ``!=`` to ``object.__ne__`` so inequality
comparisons with other types return ``NotImplemented`` and allow reflected ``__ne__`` methods.
