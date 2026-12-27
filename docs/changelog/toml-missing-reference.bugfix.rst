Name the missing reference when a TOML ``{ replace = "ref" }`` points to a table, key or environment setting that does
not exist, instead of failing with only the bare key, such as ``failed to load py.deps: 'nope'``.
