Fix ``tox man`` reporting that ``~/.local/share/man`` is on ``MANPATH`` when only ``~/.local/share/man-backup`` is.
Running ``tox man`` again through a symlink to the virtual environment now recognizes the existing man page link.
