Expand ``py{310-}`` through the latest supported Python 3 version and ``py{-312}`` from the oldest. Previously tox
selected only ``py310`` for the first range and hundreds of environments starting at ``py11`` for the second. This
applies to open-ended INI and TOML ranges with a bound from 300 through 399, regardless of the prefix.
