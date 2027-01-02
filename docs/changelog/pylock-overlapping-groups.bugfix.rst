Reject multiple matching entries for the same package in ``pylock.toml``. Previously, adding a dependency group to a
reused environment could silently replace an installed version even though a clean install failed.
