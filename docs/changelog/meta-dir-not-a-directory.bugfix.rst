``meta_dir`` now reports a file in its place the way it already reports a link, instead of failing with an internal
error traceback, and creates the directories leading to it. A nested value such as ``{tox_root}/out/meta`` used to fail
with ``FileNotFoundError``.
