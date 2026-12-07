A file where the environment temp folder goes no longer raises ``NotADirectoryError``: ``env_tmp_dir`` is reset like
``env_log_dir``, so the folder tox needs replaces the file.
