Skip :ref:`recreate_commands` when the environment directory is a symlink or Windows junction, and empty
:ref:`env_log_dir` before they run, so their log no longer lands in a link's target or overwrites the file that a link
at the log path points to.
