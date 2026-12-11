A requirement on the project itself in ``dependencies`` or ``optional-dependencies`` that carries a version or a URL,
such as ``demo-pkg==1.0`` or ``demo-pkg @ https://example.com/demo_pkg-1.0-py3-none-any.whl#sha256=...``, now reaches
the installer. tox used to drop it as a self-reference, so its version, URL and hash were lost and the installed release
could differ from the pinned one. A bare ``demo-pkg`` requirement, or one with only extras, still expands the project's
own ``optional-dependencies`` as before.
