When comparing a ``Command``, ``EnvList``, ``ConfigDefinition`` or ``CliEnv`` with an unrelated type,
``!=`` now respects the other operand's ``__ne__`` method.
