A ``dependency_groups`` requirement on the project itself that carries a version or a URL, such as ``demo-pkg==1.0`` or
``demo-pkg @ https://example.com/demo_pkg-1.0-py3-none-any.whl#sha256=...``, now reaches the installer. tox used to drop
it as a self-reference, so its version, URL and hash were lost and any other requirement depending on the project could
pull in a different release. A requirement such as ``demo-pkg[extra]>=1`` is now installed from the index instead of
expanding the project's ``optional-dependencies``; write ``demo-pkg[extra]`` to keep the expansion.
