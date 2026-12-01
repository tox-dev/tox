Skip :ref:`recreate_commands` when the environment directory is a symlink or Windows junction, and empty
:ref:`env_log_dir` before they run, so their logs stay out of link targets.
