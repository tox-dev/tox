Reject an out-of-range ``--exit-and-dump-after`` (negative, or past the thread timeout limit) with a usage error, and
ignore one from ``TOX_EXIT_AND_DUMP_AFTER`` or the user config, instead of crashing in ``faulthandler``.
