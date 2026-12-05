A single ``Command`` value in TOML configuration (for example ``install_command``) is now validated as a list of
strings, so a bare string or a non-string item raises an error instead of being passed through.
