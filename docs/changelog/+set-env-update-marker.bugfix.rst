Clear the previous environment marker when an unconditional ``set_env`` update replaces a value. This allows the legacy
``--pre`` flag to set ``PIP_PRE`` even when the previous entry was conditional.
