On Windows, an INI command argument such as ``tests{/}{posargs}`` or ``tests{/}"{env:NAME}"`` now stays one argument
when the value after ``{/}`` contains spaces, instead of splitting into extra arguments.
