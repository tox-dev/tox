Refuse to empty ``env_dir``, ``env_tmp_dir``, ``env_log_dir`` or a ``--workdir`` whose path passes through a symlink
another account owns in a directory others can write, such as ``/tmp``, instead of emptying the link's target.
