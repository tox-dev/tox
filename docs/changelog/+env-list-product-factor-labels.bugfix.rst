Fix ``{factor:...}`` substitution when ``env_list`` defines multiple ``product`` tables or bare labeled dicts so earlier
entries keep their positional and named values instead of resolving to empty strings or leaking extra positions across
matrices and ``env_base`` tables.
