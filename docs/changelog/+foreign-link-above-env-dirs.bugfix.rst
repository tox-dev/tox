Refuse to empty ``env_dir``, ``env_tmp_dir``, ``env_log_dir`` or a ``--workdir`` whose path resolves through a symlink
another account can retarget, such as a link that account owns under ``/tmp`` or any link inside a directory that
account owns, instead of emptying the link's target.
