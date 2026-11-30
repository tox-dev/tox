Reject a ``--hashseed`` value above ``4294967295`` with a usage error, instead of passing it on to the environment where
CPython aborts with ``config_init_hash_seed`` before any command runs.
