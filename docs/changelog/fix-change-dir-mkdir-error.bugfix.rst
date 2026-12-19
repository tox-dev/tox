Report the path and operating system error when tox cannot create ``change_dir`` for test commands. The environment now
fails with exit code 1 instead of printing an internal error and exiting with code 2.
