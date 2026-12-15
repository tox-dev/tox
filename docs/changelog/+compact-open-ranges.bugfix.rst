Expand open-ended factor ranges written with a compact bound, such as ``py{310-}`` and ``py{-312}``, within the compact
``py3xx`` names. Previously ``py{310-}`` expanded to ``py310`` alone, silently dropping the newer environments, and
``py{-312}`` expanded to every environment from ``py11`` to ``py312``. The same fix applies to TOML range dicts with a
compact bound, such as ``{ prefix = "py", start = 310 }``.
