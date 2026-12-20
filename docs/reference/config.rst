.. _configuration:

###############
 Configuration
###############

tox configuration can be split into two categories: core and environment specific. Core settings are options that can be
set once and used for all tox environments, while environment options are applied to the given tox environment only.

.. _compatibility-requirements:

*********************
 System requirements
*********************

tox works with the following Python interpreter implementations:

- `CPython <https://www.python.org/>`_ versions 3.11, 3.12, 3.13, 3.14, 3.15

This means tox works on the latest patch version of each of these minor versions. Previous patch versions are supported
on a best effort approach.

**************************
 Discovery and file types
**************************

With regards to the configuration format, at the moment we support the following formats:

- `TOML <https://toml.io/en/v1.0.0>`_.
- `INI <https://en.wikipedia.org/wiki/INI_file>`_ (deprecated).

Out of box tox supports five configuration locations prioritized in the following order:

.. mermaid::

    flowchart TD
        search[tox searches current directory] --> tox_ini
        tox_ini[tox.ini — INI, deprecated] -- not found --> setup_cfg[setup.cfg — INI, deprecated]
        setup_cfg -- not found --> pyproject_native[pyproject.toml — tool.tox]
        pyproject_native -- not found --> pyproject_legacy[pyproject.toml — legacy_tox_ini, deprecated]
        pyproject_legacy -- not found --> tox_toml[tox.toml — TOML]

        classDef ini fill:#dbeafe,stroke:#3b82f6,stroke-width:2px,color:#1e3a5f
        classDef toml fill:#dcfce7,stroke:#22c55e,stroke-width:2px,color:#14532d
        classDef start fill:#f3f4f6,stroke:#9ca3af,stroke-width:2px,color:#374151

        class tox_ini,setup_cfg,pyproject_legacy ini
        class pyproject_native,tox_toml toml
        class search start

1. ``tox.ini`` (INI, deprecated),
2. ``setup.cfg`` (INI, deprecated),
3. Native ``pyproject.toml`` under the ``tool.tox`` table (TOML),
4. ``pyproject.toml`` with the ``tool.tox`` table, having ``legacy_tox_ini`` key (containing INI, deprecated),
5. ``tox.toml`` (TOML).

A file passed with ``-c``/``--conf`` under another name, such as ``tox-local.toml``, is read as TOML when its name ends
in ``.toml`` and as INI otherwise, in the same order.

Historically, the INI format was created first, and TOML was added in 2024. **The INI format is deprecated** -- it keeps
working for existing projects, but it is frozen: no new features will be added to it, and it may be removed in a future
major release. Use TOML instead -- it is more robust, has proper type support, and avoids ambiguities inherent in INI
parsing (e.g. multi-line values, comment escaping). For existing INI configurations, see :ref:`how to migrate to TOML
<migrate-ini-to-toml>`.

An unescaped ``#`` starts a comment at either end of an INI value line or next to whitespace. Put a space before an
inline comment, as in ``skip_install = true #reason``. Without the space, tox reads ``true#reason`` as the value and
rejects it as a boolean. Use ``\#`` for a literal hash in any position, including at the end of an environment name such
as ``env_list = g, f\#``.

.. _toml-feature-gaps:

Format comparison
=================

Both INI and TOML support the same features with different syntax. The only INI feature without a TOML equivalent is
generative section names (see below).

**Conditional factors** -- Both INI and TOML support filtering by factor name. A factor is any dash-separated segment in
the environment name (e.g. ``py313-django50`` has factors ``py313`` and ``django50``). Additionally, the current
platform (``sys.platform`` value like ``linux``, ``darwin``, ``win32``) is automatically available as an implicit
factor. See :ref:`factors` for the naming rules and for selecting environments by factor.

.. tab:: TOML

    .. code-block:: toml

        [env_run_base]
        deps = [
            "pytest",
            { replace = "if", condition = "factor.django50", then = ["Django>=5.0,<5.1"], extend = true },
            { replace = "if", condition = "factor.django42", then = ["Django>=4.2,<4.3"], extend = true },
            { replace = "if", condition = "not factor.lint", then = ["coverage"], extend = true },
        ]
        commands = [
            { replace = "if", condition = "factor.linux", then = [["python", "-c", "print('on linux')"]], extend = true },
            { replace = "if", condition = "factor.darwin", then = [["python", "-c", "print('on mac')"]], extend = true },
            { replace = "if", condition = "factor.win32", then = [["python", "-c", "print('on windows')"]], extend = true },
        ]

    Use ``replace = "if"`` with ``factor.NAME`` conditions. Supports boolean operations (``and``, ``or``, ``not``) and
    can combine with environment variable checks (``env.VAR``).

.. tab:: INI (deprecated)

    .. code-block:: ini

        [testenv]
        deps =
            pytest
            django50: Django>=5.0,<5.1
            django42: Django>=4.2,<4.3
            !lint: coverage
        commands =
            linux: python -c 'print("on linux")'
            darwin: python -c 'print("on mac")'
            win32: python -c 'print("on windows")'

    Supports simple factors (``django50:``), multiple factors (``py313,py312:``), and negation (``!lint:``). Any
    multi-line setting (``deps``, ``commands``, ``set_env``, etc.) can use factor conditions.

Platform factors work in any environment without requiring the platform name in the environment name.

**Generative environment lists** -- Both INI and TOML support generating environment lists from factor combinations.

.. tab:: TOML

    .. code-block:: toml

        env_list = [
            "lint",
            { prefix = "3.", start = 12, stop = 14 },
            { product = [["3.12", "3.13", "3.14"], ["django42", "django50"]] },
        ]

    Each ``env_list`` item is one of four structured shapes: a literal string, a bare range dict
    (``{ prefix = "3.", start = 12, stop = 14 }``) for a single axis, a labeled dict
    (``{ ecosystem = ["oci", "python"] }``) that also registers a ``{factor:label}`` name, or a ``product`` dict
    that computes the Cartesian product of multiple factor groups and joins each combination with ``-``.
    A ``product`` dict also accepts an ``exclude`` key to skip specific combinations. TOML never interprets curly
    braces inside string items — composition is always via these dicts.

.. tab:: INI (deprecated)

    .. code-block:: ini

        [tox]
        env_list = py3{12,13,14}-django{42,50}

    Curly-brace expressions expand into the Cartesian product of all combinations. This generates 6 environments:
    ``py312-django42``, ``py312-django50``, ..., ``py314-django50``. Ranges are also supported: ``py3{12-14}`` expands
    to ``py312``, ``py313``, ``py314``. Open-ended ranges expand to the `supported CPython versions
    <https://devguide.python.org/versions/>`_ at the time of the tox release: ``py3{10-}`` expands up to the latest
    supported version, ``py3{-13}`` expands down to the oldest supported one. The compact forms ``py{310-}`` and
    ``py{-313}`` select the same environments. tox ignores spaces around a range and, when both bounds are present,
    on either side of the dash. For example, ``py3{ 12-14 }`` and ``py3{12 - 14}`` expand like ``py3{12-14}``.

**Generative section names** -- INI section headers can use the same curly-brace expansion:

.. code-block:: ini

    [testenv:py3{12,13}-{x86,x64}]
    envdir =
        x86: .venv-x86
        x64: .venv-x64

TOML does not support generative section names, but you can use ``env_base`` templates (see :ref:`env-base-templates`)
to generate multiple environments from a single definition:

.. code-block:: toml

    [env_base.build]
    factors = [["py312", "py313"], ["x86", "x64"]]
    env_dir = { replace = "if", condition = "factor.x86", then = ".venv-x86", "else" = ".venv-x64" }
    commands = [["python", "-c", "print('ok')"]]

This generates ``build-py312-x86``, ``build-py312-x64``, ``build-py313-x86``, ``build-py313-x64`` -- each inheriting
from the template and resolving factor conditions per environment.

.. _env-base-templates:

Environment base templates
--------------------------

``env_base`` sections define named templates that generate multiple environments from factor combinations. Each template
requires a ``factors`` key -- a list of factor groups whose Cartesian product determines which environments are created.
The template name is joined with each factor combination using ``-``:

.. code-block:: toml

    [env_base.test]
    factors = [["3.13", "3.14"]]
    deps = ["pytest>=8"]
    commands = [["pytest"]]

This generates ``test-3.13`` and ``test-3.14``. For multi-dimensional matrices:

.. code-block:: toml

    [env_base.django]
    factors = [["py312", "py313"], ["django42", "django50"]]
    deps = [
        "pytest",
        { replace = "if", condition = "factor.django42", then = ["Django>=4.2,<4.3"], extend = true },
        { replace = "if", condition = "factor.django50", then = ["Django>=5.0,<5.1"], extend = true },
    ]
    commands = [["pytest"]]

This generates 4 environments: ``django-py312-django42``, ``django-py312-django50``, ``django-py313-django42``,
``django-py313-django50``.

**Inheritance chain:** settings resolve in this order: ``[env.{name}]`` (explicit overrides) → ``[env_base.{template}]``
(template defaults) → ``[env_run_base]`` (global defaults).

**Factor groups** can be:

- A list of strings: ``["a", "b"]``
- A range dict: ``{ prefix = "py3", start = 12, stop = 14 }`` (generates ``py312``, ``py313``, ``py314``)
- A labeled dict: ``{ ecosystem = ["oci", "python"] }`` (same as a list, but registers the label for substitution)
- A labeled range dict: ``{ py_version = { prefix = "3.", start = 12, stop = 14 } }`` (a range that also registers a
  label)
- A labeled values dict: ``{ django_version = { values = ["django42", "django50"], default = "django50" } }`` (a list
  with a declared default)
- Mixed in the same ``factors`` list for Cartesian products

The template name itself does not appear as a runnable environment -- only the generated names do.

.. _factor-label-substitution:

Factor label substitution
^^^^^^^^^^^^^^^^^^^^^^^^^

.. versionadded:: 4.49.0

Factor groups can be labeled by using a single-key dict instead of a plain list. The label enables ``{factor:label}``
substitution in any string value (descriptions, commands, deps, set_env, etc.), resolving to the value the labeled group
contributed to the current environment name, even when another group lists the same value: with ``source`` and
``target`` groups both listing ``py312`` and ``py313``, ``migrate-py313-py312`` resolves ``{factor:source}`` to
``py313`` and ``{factor:target}`` to ``py312``. Every factor group also receives a positional label (``0``, ``1``, ...)
automatically.

**Named labels** -- use a single-key dict to name a factor group:

.. code-block:: toml

    [env_base.sync]
    factors = [{ecosystem = ["oci", "python", "js"]}, {target = ["pw", "tt"]}]
    description = "Sync {factor:ecosystem} artifacts to {factor:target}"
    commands = [["sync-tool", "--ecosystem", "{factor:ecosystem}"]]

For ``sync-oci-pw``, the description resolves to ``Sync oci artifacts to pw`` and the command receives ``--ecosystem
oci``.

A range dict takes a label when you nest it under one:

.. code-block:: toml

    [env_base.test]
    factors = [
        { py_version = { prefix = "3.", start = 12, stop = 14 } },
        { django_version = ["django42", "django50"] },
    ]
    description = "Test on Python {factor:py_version} against {factor:django_version}"

.. versionadded:: 4.61

    Labels on range dicts.

**Positional labels** -- plain lists automatically get index-based labels:

.. code-block:: toml

    [env_base.task]
    factors = [["oci", "python"], ["pw", "tt"]]
    description = "Run {factor:0} on {factor:1}"

For ``task-oci-pw``, the description resolves to ``Run oci on pw``. Labeled dicts also support positional access:
``{factor:0}`` and ``{factor:ecosystem}`` both resolve to ``oci`` when the labeled dict is in position 0.

**In product matrices** -- labeled factor groups work in ``env_list`` product dicts too:

.. code-block:: toml

    env_list = [
        { product = [["sync"], {ecosystem = ["oci", "python"]}, {target = ["pw", "tt"]}] },
    ]

    [env_run_base]
    description = "Sync {factor:ecosystem} to {factor:target}"

Each ``product`` numbers its own groups from zero. If several products use the same label, tox takes its value from the
product that generated the environment. An excluded combination only supplies values when you select it explicitly and
no other product generated that environment.

**Defaults** -- ``{factor:label:fallback}`` uses ``fallback`` when the label is unknown, following the same convention
as ``{env:VAR:default}``.

A factor group can declare its own default instead, so every use site stays short:

.. code-block:: toml

    [env_base.test]
    factors = [
        { py_version = { prefix = "3.", start = 12, stop = 14 } },
        { django_version = { values = ["django42", "django50"], default = "django50" } },
    ]
    description = "Test {factor:django_version} on Python {factor:py_version}"

A range dict takes ``default`` in the same table as ``prefix``.

The declared default must be one of the group's own factors. It applies when no factor of the group is active in the
environment name, which happens in an ``[env.NAME]`` section outside the matrix. A ``{factor:label:fallback}`` written
at the use site wins over it.

.. versionadded:: 4.61

    The ``values`` and ``default`` keys.

**Overriding a label for one run** -- set ``TOX_FACTOR_<label>`` to make ``{factor:<label>}`` resolve to that value,
whatever the environment name says:

.. code-block:: console

    $ env TOX_FACTOR_django_version=django61 tox run -e test-3.14-django50

This installs ``Django61`` while still running the ``test-3.14-django50`` environment, which is useful for a one-off
check against a version the matrix does not list. The variable only applies to labels the configuration declares, and it
does not change which environments exist or what they are called. Setting the variable to an empty value still counts as
an override, so ``{factor:<label>}`` resolves to an empty string instead of falling back to the environment's own factor
or an inline default.

.. versionadded:: 4.61

    The ``TOX_FACTOR_<label>`` override.

**Comparison with conditionals** -- ``{factor:label}`` replaces nested ``replace = "if"`` chains when the substituted
value equals the factor name itself. For values that don't match factor names (e.g., mapping ``pw`` to
``production-west-cluster``), use ``replace = "if"`` with ``factor.NAME`` conditions.

**Reserved names** -- the following cannot be used as label names: ``env``, ``posargs``, ``tty``, ``glob``, ``factor``.

.. _tox-ini:

``tox.ini``
===========

This configuration file uses:

- ``tox`` section to host core configuration,
- ``testenv:{env_name}`` section to host environment configuration,
- ``testenv`` section as base configuration for run environments (fallback location for missing values for a test/run
  environment),
- ``pkgenv`` section as base configuration for package environments (fallback location for missing values for a package
  environment).

For example:

.. code-block:: ini

    [tox]
    requires =
        tox >= 4.20
    env_list =
        3.14t
        3.14
        3.13
        3.12
        type

    [testenv]
    deps = pytest
    commands = pytest tests

    [testenv:type]
    deps = mypy
    commands = mypy src

``setup.cfg``
=============

This configuration file uses:

- ``tox:tox`` section to host core configuration,
- ``testenv:{env_name}`` section to host environment configuration,
- ``testenv`` section as base configuration for run environments (fallback location for missing values for a test/run
  environment),
- ``pkgenv`` section as base configuration for package environments (fallback location for missing values for a package
  environment).

.. code-block:: ini

    [tox:tox]
    requires =
        tox >= 4.0
    env_list =
        3.14t
        3.14
        3.13
        3.12
        type

    [testenv]
    deps = pytest
    commands = pytest tests

    [testenv:type]
    deps = mypy
    commands = mypy src

``pyproject.toml`` - INI
========================

This configuration file is equivalent to :ref:`tox.ini <tox-ini>` format, with the difference that the text is stored
instead inside the ``pyproject.toml`` file under the ``tool.tox`` table and ``legacy_tox_ini`` key:

.. code-block:: toml

    [tool.tox]
    legacy_tox_ini = """
        [tox]
        requires =
            tox >= 4.0
        env_list =
            3.14
            3.13
            3.12
            type

        [testenv]
        deps = pytest
        commands = pytest tests

        [testenv:type]
        deps = mypy
        commands = mypy src
    """

.. _pyproject-toml-native:

``pyproject.toml`` - native
===========================

We support native TOML configuration via the ``pyproject.toml`` files ``tool.tox`` table. This configuration file uses:

- ``tool.tox`` table to host core configuration,
- ``tool.tox.env.{env_name}`` table to host environment configuration,
- ``tool.tox.env_run_base`` table as base configuration for run environments (fallback location for missing values for a
  test/run environment),
- ``tool.tox.env_pkg_base`` table as base configuration for package environments (fallback location for missing values
  for a package environment).

.. code-block:: toml

    [tool.tox]
    requires = ["tox>=4.19"]
    env_list = ["3.14t", "3.14", "3.13", "3.12", "type"]

    [tool.tox.env_run_base]
    description = "Run test under {base_python}"
    commands = [["pytest"]]

    [tool.tox.env.type]
    description = "run type check on code base"
    deps = ["mypy==1.18.2", "types-cachetools>=5.5.0.20240820", "types-chardet>=5.0.4.6"]
    commands = [["mypy", "src{/}tox"], ["mypy", "tests"]]

``tox.toml``
============

This configuration file is equivalent to :ref:`pyproject.toml - native <pyproject-toml-native>` with the difference that
it lives in a separate dedicated files and accordingly the ``tool.tox`` sub-table is no longer required.

For example:

.. code-block:: toml

    requires = ["tox>=4.19"]
    env_list = ["3.14t", "3.14", "3.13", "3.12", "type"]

    [env_run_base]
    description = "Run test under {base_python}"
    commands = [["pytest"]]

    [env.type]
    description = "run type check on code base"
    deps = ["mypy==1.18.2", "types-cachetools>=5.5.0.20240820", "types-chardet>=5.0.4.6"]
    commands = [["mypy", "src{/}tox"], ["mypy", "tests"]]

.. _conf-core:

******
 Core
******

The following options are set in the ``[tox]`` section of ``tox.ini``, the ``[tox:tox]`` section of ``setup.cfg``, or
the top level of ``tox.toml``. Placing these options in an environment section (e.g. ``[testenv]``) has no effect. Run
``tox config`` or ``tox run -v`` to check for misplaced keys.

.. conf::
    :keys: requires
    :default: tox
    :version_added: 3.2.0

    Specify a list of :pep:`508` compliant dependencies that must be satisfied in the Python environment hosting tox when
    running the tox command. If any of these dependencies are not satisfied will automatically create a provisioned tox
    environment that does not have this issue, and run the tox command within that environment. See
    :ref:`provision_tox_env` for more details. tox always appends itself to this list, as ``tox>=<min_version>`` when
    :ref:`min_version` is set.

    A requirement containing a line break or ending in a backslash is refused before provisioning installs it.

    While a plugin listed here is missing, tox does not know its command line options. Put ``--no-provision``, ``-x``,
    ``--workdir``, ``--discover``, ``--skip-env-install`` and ``--runner`` before such an option; after it, tox stops
    with exit code 2.

    For a direct URL requirement, tox checks the installed distribution's :pep:`610` ``direct_url.json`` against the
    requested URL, subdirectory, and supported archive hash. `pip <https://pip.pypa.io/en/stable/>`_ discards fragment
    fields such as ``egg``; these do not affect origin matching. Missing or different origin metadata triggers
    provisioning.
    Installers must omit sensitive URL credentials from that record. If credentials are omitted, tox cannot verify a
    credentialed direct URL without an archive hash and reports an error. Pin a ``sha256`` archive hash to verify it.
    INI values keep the ``#`` in ``pkg.whl#sha256=...``. The escape ``\#`` still works. TOML keeps ``#`` unchanged.

     .. tab:: TOML

        .. code-block:: toml

           [tool.tox]
           requires = [
             "tox>=4",
             "virtualenv>20.2",
           ]

     .. tab:: INI (deprecated)

        .. code-block:: ini

         [tox]
         requires =
             tox>=4
             virtualenv>20.2

.. conf::
    :keys: min_version, minversion
    :default: unset
    :version_deprecated: 4.28.0
    :version_added: 2.4

    **DEPRECATED** Prefer requiring a minimum tox version via :ref:`requires`.

    A string to define the minimal tox version required to run. If the host's tox version is less than this, it will
    automatically create a provisioned tox environment that satisfies this requirement. See :ref:`provision_tox_env`
    for more details.

.. conf::
    :keys: provision_tox_env
    :default: .tox
    :version_added: 3.8.0

    Name of the tox environment used to provision a valid tox run environment.

    .. note::

       The provisioning environment does not inherit settings from ``env_run_base`` (TOML) or ``[testenv]`` (INI).
       It must be explicitly configured if you need to customize it (e.g. ``env.".tox"`` in TOML or
       ``[testenv:.tox]`` in INI).

    .. versionchanged:: 3.23.0

       When tox is invoked with the ``--no-provision`` flag, the provision won't be attempted,  tox will fail instead.

.. conf::
    :keys: env_list, envlist
    :default: <empty list>
    :version_added: 1.0

    A list of environments to run by default (when the user does not specify anything during the invocation).

    tox resolves this list before it selects packaging environments. At that point a reference to a packaging
    environment can read an inherited run setting or use its fallback for a key the packager has yet to register.
    Use a separate configuration section for values that determine which environments run.

    In INI configuration, a substitution within an environment name cannot add a comma, line break or brace group,
    or form a numeric range. For example, tox rejects ``{env:DB}-16, lint`` when ``DB=17`` because ``17-16`` would
    expand to two environments.
    Put a substitution on its own entry to supply several environments. As a whole member of a factor group, as in
    ``unit-{sqlite,{env:BACKEND}}``, it can supply several members of that group, but not a brace or line break.

    .. versionchanged:: 3.4.0

       Which tox environments are run during the tox invocation can be further filtered via the operating system
       environment variable ``TOX_SKIP_ENV`` regular expression (e.g. ``py27.*`` means **don't** evaluate environments
       that start with the key ``py27``). Skipped environments will be logged at level two verbosity level.

.. conf::
    :keys: skip_missing_interpreters
    :default: False
    :version_added: 1.7.2

    Setting this to ``true`` will force ``tox`` to return success even if some of the specified environments were
    missing. This is useful for some CI systems or when running on a developer box, where you might only have a subset
    of all your supported interpreters installed but don't want to mark the build as failed because of it. The
    ``--skip-missing-interpreters`` command line switch overrides this setting, unless you pass it ``config``.

.. conf::
    :keys: tox_root, toxinidir
    :version_added: 1.6.1

    The root directory for the tox project. By default, this is the directory containing the configuration file; tox
    resolves a relative override against that directory.

    For relative values of :ref:`work_dir`, :ref:`temp_dir`, :ref:`package_root`, :ref:`env_dir`, :ref:`env_tmp_dir`,
    :ref:`env_log_dir`, :ref:`meta_dir`, :ref:`pkg_dir` and :ref:`package_glob`, tox uses :ref:`tox_root` as the base,
    including when tox starts elsewhere with ``-c``. The same rule applies to relative interpreter paths in
    :ref:`base_python` and :ref:`default_base_python`. Absolute values keep their configured location.

.. conf::
    :keys: config_file_path
    :constant:

    A constant holding the absolute path of the configuration file tox loaded, also when tox starts elsewhere with a
    relative ``-c`` or ``--root``.

.. conf::
    :keys: tox_root_name
    :constant:

    A constant holding the name of the :ref:`tox_root` directory. Combine it with ``{home}`` to give each project its
    own location outside the project tree, as :ref:`work_dir` shows.

.. conf::
    :keys: home
    :constant:

    A constant holding the user's home directory.

.. conf::
    :keys: work_dir, toxworkdir
    :default: {tox_root}/.tox
    :version_added: 1.0
    :version_changed: 4.60

    Directory for tox to generate its environments into, will be created if it does not exist.

    Use the ``{home}`` and ``{tox_root_name}`` substitutions to keep tox environments outside of the project tree, in a
    location unique per project, similar to ``virtualenvwrapper``:

    .. code-block:: toml

        work_dir = "{home}/.local/state/tox/{tox_root_name}"

    tox resolves a relative configured value against :ref:`tox_root`. The ``--workdir`` CLI flag and the user-level
    configuration file take the value as a literal path, without substitution. See :ref:`howto_out_of_tree_envs` for a
    walk-through and :ref:`work-dir-placement` for the trade-offs. On POSIX, tox refuses a ``--workdir`` path that
    resolves through a symlink another account can retarget, as :ref:`env_dir` describes.

    On POSIX, a work directory that tox creates is accessible only by its owner (mode ``0700``). Under a permissive
    umask such as ``002`` the environments inside it are writable by a group, and the private work directory keeps
    other accounts from reaching them. A process that runs as another account, such as a helper started through
    ``sudo`` that drops its privileges, then cannot read an environment and reports ``ModuleNotFoundError`` for an
    installed package.

    To let other accounts read the environments, create the work directory before the first run, or change its mode
    afterwards. tox keeps the permissions of an existing work directory that only the project's writers can change:

    .. code-block:: bash

        mkdir -m 755 .tox  # before the first run
        chmod o+rx .tox  # or on an existing work directory

    tox stops with an error naming the owner and mode when an account that cannot change the project can change the work
    directory, or a directory between it and the project (the filesystem root when the work directory is outside the
    project): another account owns it, or it is group or world writable without the sticky bit while the project is not.
    When ``--root`` names a directory that does not exist yet, its nearest existing parent stands in for the project. A
    work directory inside the project that you own is made private and emptied instead, as :ref:`temp_dir` describes. A
    directory such as ``/tmp/tox`` that another account created first fails this check; pick a work directory under your
    home folder, or delete the existing one and let tox create it.

    The work directory, or a directory between it and :ref:`tox_root`, may be a symlink or Windows junction, for example
    to keep the environments on another disk. Since a link can arrive with a checkout, tox follows it only to an empty
    directory, a new directory under an existing link target, or a directory a tox run already used (one holding the
    ``CACHEDIR.TAG`` file tox writes, or an environment from tox older than 4.39). tox cannot tell whether that run was
    for this project. For any other target the run fails before tox changes anything; delete the link or point it at an
    empty directory.

.. conf::
    :keys: temp_dir
    :default: {work_dir}/.tmp
    :version_added: 3.5

    Directory for tox temporary files. Each package build creates a separate copy here so parallel runs do not share the
    same staged package.

    If this directory is a symlink or Windows junction inside :ref:`work_dir`, tox replaces the link with a directory.
    A configured path outside :ref:`work_dir` may remain a link. On POSIX, package staging rejects a path that an
    account unable to change the project directory can rename. A work directory left writable by such accounts is made private and emptied
    once at the start of a run, so tox recreates its environments. Before emptying it, tox removes group and other write
    access from every directory inside it. If an entry is owned by such an account or cannot be removed, this and later
    runs fail, with the work directory closed to other accounts, until it is empty. New work, temporary or staging
    directories that package staging needs are owner-only. Existing directories that only the project's writers can
    change keep their permissions.

.. conf::
    :keys: venv_redirect
    :default: unset
    :version_added: 4.64.0

    .. warning::

        This option is provisional because :pep:`832` is still a draft, and tox follows the PEP as it changes. A minor or
        patch release may change this option, :ref:`venv_redirect_env` and the file tox writes in backward incompatible
        ways.

    Point a :pep:`832` ``.venv`` redirect file next to the configuration file at a tox environment, so that editors such
    as VS Code or PyCharm offer it as the project interpreter. The file holds a single line: the environment directory,
    relative to the file with forward slashes when it lives under the project, absolute otherwise. tox writes it at the
    end of a run for the environment named by :ref:`venv_redirect_env` or, when that is unset, one named ``dev``, else
    the first that installs the project in development mode. Without such an environment tox writes nothing, and it
    writes the file only after the picked environment completes setup in that run. tox removes the file while it
    recreates that environment. ``tox devenv`` points the file at the environment it creates, replacing any
    redirect file, and later runs leave that redirect in place. tox tells virtualenv to write no redirect file of its
    own.

    tox leaves a ``.venv`` directory or symlink alone, and a redirect file pointing outside the :ref:`work_dir` and the
    tox environments, since then the user or another tool chose the environment.

    On Windows, tox warns instead of writing a redirect when any directory in the project path is a reparse point, such
    as a symlink or junction.

    Left unset, tox writes the redirect file unless a tox environment's :ref:`env_dir` is the ``.venv`` path, since that
    environment is the project's ``.venv``. With ``true``, tox writes it and fails the run before any environment starts
    when such an environment exists; with ``false``, tox writes nothing. When a file sits where an environment should
    live, tox deletes it if it is a redirect file tox wrote, and otherwise fails that environment with an error naming the
    file.

.. conf::
    :keys: venv_redirect_env
    :version_added: 4.64.0

    This option is provisional, like :ref:`venv_redirect`.

    The name of the tox environment the ``.venv`` redirect file points at, overriding the pick described under
    :ref:`venv_redirect`. tox waits for that environment to complete setup in the current run. It warns if no
    environment has the name.

.. conf::
    :keys: no_package, skipsdist
    :default: false
    :version_added: 1.6

    Flag indicating to perform the packaging operation or not. Set it to ``true`` when using tox for an application,
    instead of a library.

.. conf::
    :keys: package_env, isolated_build_env
    :default: .pkg
    :version_added: 3.3.0

     Default name of the virtual environment used to create a source distribution from the source tree.

.. conf::
    :keys: package_root, setupdir
    :default: {tox_root}
    :version_added: 1.0

     Directory containing build metadata, such as ``pyproject.toml`` or ``setup.py``. A packaging environment can set
     its own value for the build source, static package dependencies, and ``editable-legacy`` installs. :ref:`pylock`
     files and :ref:`dependency_groups` use the core ``package_root``.

.. conf::
    :keys: labels
    :default: <empty dictionary>
    :version_added: 4.0

    A mapping of label names to environments it applies too. For example:

     .. tab:: TOML

        .. code-block:: toml

           [tool.tox]
           labels = { test = ["3.14t", "3.14", "3.13", "3.12"], static = ["ruff", "mypy"] }

     .. tab:: INI (deprecated)

        .. code-block:: ini

           [tox]
           labels =
                test = 3.14t, 3.14, 3.13, 3.12
                static = ruff, mypy

.. conf::
    :keys: on_platform
    :constant:
    :version_added: 4.17

    A constant holding the platform of the tox runtime environment.

.. conf::
    :keys: host_python
    :constant:

    A constant holding the path of the Python interpreter running tox itself, rather than that of any tox
    environment.

Python language core options
============================

.. conf::
    :keys: ignore_base_python_conflict, ignore_basepython_conflict
    :default: False
    :version_added: 3.1

     .. versionadded:: 3.1.0

     tox allows setting the Python version for an environment via the :ref:`base_python` setting. If that's not set tox
     can set a default value from the environment name (e.g. ``3.10`` or ``py310`` implies Python 3.10). Matching up the Python
     version with the environment name has became expected at this point, leading to surprises when some configs don't
     do so. To help with sanity of users, an error will be raised whenever the environment name version does not match
     up with this expectation.

     Furthermore, we allow hard enforcing this rule by setting this flag to ``true``. In such cases we ignore the
     :ref:`base_python` and instead always use the base Python implied from the Python name. This allows you to configure
     :ref:`base_python` in the :ref:`base` section without affecting environments that have implied base Python versions.

     **This flag handles two types of conflicts:**

     1. **Explicit setting vs. environment name**: When :ref:`base_python` is explicitly set but conflicts with the
        version extracted from the environment name. Setting this to ``true`` uses the version from the environment name.

     2. **Multiple version factors in environment name** (since 4.47.3): When the environment name itself contains
        multiple factors that look like Python versions (e.g., ``unit-py3.10-2.16`` where both ``py3.10`` and ``2.16``
        match Python version patterns). Setting this to ``true`` falls back to :ref:`default_base_python` instead of
        raising an error. To avoid this ambiguity, prefix non-Python version factors (e.g. use ``ac2.16`` instead of
        ``2.16``).

.. _conf-testenv:

*****************
 tox environment
*****************

These are configuration for the tox environments (either packaging or run type). Set these in ``[testenv]`` (INI),
``env_run_base`` (TOML), or per-environment sections. Placing these options in the core ``[tox]`` section has no effect.
Run ``tox config`` or ``tox run -v`` to check for misplaced keys.

Base options
============

.. conf::
    :keys: envname, env_name
    :constant:
    :version_added: 4.0

    The name of the tox environment.

.. conf::
    :keys: env_dir, envdir
    :default: {work_dir}/{env_name}
    :version_added: 1.5

    Directory assigned to the tox environment. tox resolves a relative value against :ref:`tox_root`. If you move or
    copy a virtual environment to another directory, tox recreates it on the next run because installed console scripts
    refer to the interpreter by its absolute path.

    If this directory already contains files and ``.tox-info.json`` has no usable record of the environment, tox stops
    and names the directory. Inspect its contents before passing ``--recreate`` to remove them and build the environment.
    If :ref:`recreate` is explicitly false, move the directory aside instead. That setting overrides ``--recreate``.

    tox empties this directory, :ref:`env_tmp_dir` and :ref:`env_log_dir`, so it refuses a symlink or Windows junction at
    any directory leading to one of them: below :ref:`work_dir` for a directory inside the work directory, below
    :ref:`tox_root` for one elsewhere in the project. The work directory itself may be a link.

    In these three directory settings, an environment variable cannot supply a ``..`` path component. Write a parent
    directory directly in the configuration if needed, for example ``../logs/{env:SUITE}``.

    On POSIX, tox fails the environment before emptying this directory, :ref:`env_tmp_dir` or :ref:`env_log_dir` when
    resolving the path meets a symlink another account can retarget: one inside a directory that account owns, or one
    that account owns inside a directory others can write, such as a link under ``/tmp``. That account could point the
    link at any of your directories. tox checks every link it meets, including where your own links point. Links only
    you or ``root`` can change are followed.

.. conf::
    :keys: env_tmp_dir, envtmpdir
    :default: {work_dir}/{env_name}/tmp
    :version_added: 0.5

    A folder that is always reset at the start of the run.

    An empty path, including one produced by an unset ``{env:...}`` substitution, is a configuration error.

.. conf::
    :keys: env_log_dir, envlogdir
    :default: {work_dir}/{env_name}/log
    :version_added: 0.5

    A folder containing log files about tox runs. It's always reset at the start of the run. Currently contains every
    process invocation in the format of ``<index>-<run name>.log``, and details the execution request (command,
    environment variables, current working directory, etc.) and its outcome (exit code and standard output/error
    content).

.. conf::
    :keys: platform
    :version_added: 2.0

    Run on platforms that match this regular expression (empty means any platform). If a non-empty expression is defined
    and does not match against the ``sys.platform`` string the entire test environment will be skipped and none of the
    commands will be executed. An invalid regular expression fails the environment instead of skipping it. Running
    ``tox -e <platform_name>`` will run commands for a particular platform and skip the rest.

.. conf::
    :keys: pass_env, passenv
    :default: <empty list>
    :version_added: 2.0

    Environment variables to pass on to the tox environment. The values are evaluated as UNIX shell-style wildcards, see
    `fnmatch <https://docs.python.org/3/library/fnmatch.html>`_  If a specified environment variable doesn't exist in the
    tox invocation environment it is ignored. The list of environment variable names is not case sensitive, for example:
    passing ``A`` or ``a`` will pass through both ``A`` and ``a``.

    Some variables are always passed through to ensure the basic functionality of standard library functions or tooling like
    pip. This is also not case sensitive on all platforms except Windows.

     .. list-table:: Environment Variables per Operating System
         :widths: 25 25 25 25
         :header-rows: 1

         *   - Environment Variable
             - Linux
             - MacOS
             - Windows
         *   - https_proxy
             - ✅
             - ✅
             - ✅
         *   - http_proxy
             - ✅
             - ✅
             - ✅
         *   - no_proxy
             - ✅
             - ✅
             - ✅
         *   - LANG
             - ✅
             - ✅
             - ✅
         *   - LANGUAGE
             - ✅
             - ✅
             - ✅
         *   - CURL_CA_BUNDLE
             - ✅
             - ✅
             - ✅
         *   - SSL_CERT_FILE
             - ✅
             - ✅
             - ✅
         *   - CC
             - ✅
             - ✅
             - ✅
         *   - CFLAGS
             - ✅
             - ✅
             - ✅
         *   - CCSHARED
             - ✅
             - ✅
             - ✅
         *   - CXX
             - ✅
             - ✅
             - ✅
         *   - CPPFLAGS
             - ✅
             - ✅
             - ✅
         *   - LD_LIBRARY_PATH
             - ✅
             - ✅
             - ✅
         *   - LDFLAGS
             - ✅
             - ✅
             - ✅
         *   - HOME
             - ✅
             - ✅
             - ✅
         *   - FORCE_COLOR
             - ✅
             - ✅
             - ✅
         *   - NO_COLOR
             - ✅
             - ✅
             - ✅
         *   - TMPDIR
             - ✅
             - ✅
             - ❌
         *   - TEMP
             - ❌
             - ❌
             - ✅
         *   - TMP
             - ❌
             - ❌
             - ✅
         *   - USERPROFILE
             - ❌
             - ❌
             - ✅
         *   - PATHEXT
             - ❌
             - ❌
             - ✅
         *   - MSYSTEM
             - ❌
             - ❌
             - ✅
         *   - WINDIR
             - ❌
             - ❌
             - ✅
         *   - APPDATA
             - ❌
             - ❌
             - ✅
         *   - LOCALAPPDATA
             - ❌
             - ❌
             - ✅
         *   - PROGRAMDATA
             - ❌
             - ❌
             - ✅
         *   - PROGRAMFILES(x86)
             - ❌
             - ❌
             - ✅
         *   - SYSTEMDRIVE
             - ❌
             - ❌
             - ✅
         *   - SYSTEMROOT
             - ❌
             - ❌
             - ✅
         *   - COMSPEC
             - ❌
             - ❌
             - ✅
         *   - PROCESSOR_ARCHITECTURE
             - ❌
             - ❌
             - ✅
         *   - NUMBER_OF_PROCESSORS
             - ❌
             - ❌
             - ✅
         *   - PIP_*
             - ✅
             - ✅
             - ✅
         *   - VIRTUALENV_*
             - ✅
             - ✅
             - ✅
         *   - NETRC
             - ✅
             - ✅
             - ✅
         *   - NIX_LD*
             - ✅
             - ✅
             - ❌
         *   - NIX_LD_LIBRARY_PATH
             - ✅
             - ✅
             - ❌
         *   - PYTHON_GIL
             - ✅
             - ✅
             - ✅
         *   - SSH_AGENT_PID
             - ✅
             - ✅
             - ❌
         *   - SSH_AUTH_SOCK
             - ✅
             - ✅
             - ❌

    If the environment variable ``CI`` is present, ``__TOX_ENVIRONMENT_VARIABLE_ORIGINAL_CI`` will be set to the value of ``CI``. The ``CI`` variable itself will not be passed through.

    More environment variable-related information can be found in :ref:`environment variable substitutions`.

.. conf::
    :keys: disallow_pass_env
    :default: <empty list>
    :version_added: 4.36

    Environment variable patterns to exclude after :ref:`pass_env` glob expansion. Uses the same
    :py:mod:`fnmatch` wildcard syntax as ``pass_env``. Applied after ``pass_env`` patterns are resolved against the
    host environment and before ``set_env`` values are applied:

    .. tab:: TOML

       .. code-block:: toml

          [env_run_base]
          pass_env = ["FOO_*"]
          disallow_pass_env = ["FOO_SECRET"]

    .. tab:: INI (deprecated)

       .. code-block:: ini

          [testenv]
          pass_env = FOO_*
          disallow_pass_env = FOO_SECRET

    In this example, all environment variables matching ``FOO_*`` are passed through except ``FOO_SECRET``.
    As with :ref:`pass_env`, patterns cannot contain ASCII whitespace. In INI files, separate patterns with commas
    (``disallow_pass_env = FOO_SECRET, FOO_TOKEN``) or put each pattern on its own line.

.. conf::
    :keys: set_env, setenv
    :version_added: 1.0

    A dictionary of environment variables to set when running commands in the tox environment. Every entry needs a
    non-empty name: ``=value`` in INI or ``"" = "value"`` in TOML fails.

    When tox queries a Python interpreter or creates a virtual environment, it resolves relative entries in
    ``PYTHONPATH`` against :ref:`tox_root`, whether supplied by :ref:`set_env` or :ref:`pass_env`. On Windows, use an
    absolute path for a directory on another drive. A relative entry requires a project root without the path-list
    separator (``:`` on POSIX, ``;`` on Windows). Commands receive ``PYTHONPATH`` as configured and resolve relative entries
    from :ref:`change_dir`.

    In addition, there is an option to include an existing environment file. See the different syntax for TOML and INI below.

     .. tab:: TOML

        .. code-block:: toml

           [tool.tox.env_run_base]
           set_env = { file = "conf{/}local.env", TEST_TIMEOUT = "30" }

     .. tab:: INI (deprecated)

        .. code-block:: ini

           [testenv]
           set_env = file|conf{/}local.env
                TEST_TIMEOUT = 30


     The env file path may include previously defined tox variables:


     .. tab:: TOML

        .. code-block:: toml

           [tool.tox.env_run_base]
           set_env = { file = "{env:variable}" }

     .. tab:: INI (deprecated)

        .. code-block:: ini

           [testenv]
           set_env = file|{env:variable}


     .. note::

        Environment files are processed using the following rules:

        - lines end at LF, CRLF or CR; an embedded Unicode separator does not start another entry,
        - blank lines are ignored,
        - lines starting with the ``#`` character are ignored,
        - each line is in KEY=VALUE format; both the key and the value are stripped,
        - NUL characters in keys and values are rejected,
        - a leading ``export`` followed by a space or tab is ignored, so ``export KEY=value`` sets ``KEY``,
        - there is no special handling of quotation marks, they are part of the key or value,
        - PEP-508 markers are not supported in environment files, so a ``;`` is a plain value character.

        A line without ``=`` or with an empty name, such as ``=value``, fails with the file path and line number. tox
        omits the line's text from the error.

    **Conditional environment variables**

    .. versionadded:: 4.33

    Environment variables can be set conditionally based on PEP-508 environment markers. If the marker evaluates to
    false, the variable will not be set.

    .. note::

       Markers are evaluated against the Python interpreter running tox (the host Python), not the target environment's
       Python interpreter. This means markers like ``python_version`` reflect tox's Python version, not the target's.
       For platform-specific conditions (e.g., ``sys_platform``, ``os_name``), this is typically the desired behavior
       since the target environment runs on the same platform.

    .. tab:: TOML

        .. code-block:: toml

           [tool.tox.env_run_base]
           set_env.LINUX_VAR = { value = "1", marker = "sys_platform == 'linux'" }
           set_env.WIN_VAR = { value = "1", marker = "sys_platform == 'win32'" }

           # Can also be combined with replace directives
           set_env.CONDITIONAL = { replace = "env", name = "MY_VAR", default = "fallback", marker = "sys_platform == 'linux'" }

    .. tab:: INI (deprecated)

        .. code-block:: ini

           [testenv]
           set_env =
               LINUX_VAR = 1; sys_platform == 'linux'
               DARWIN_VAR = 1; sys_platform == 'darwin'
               WIN_ONLY = 1; sys_platform == 'win32'

    The ``KEY = VALUE; marker`` syntax applies to INI ``set_env`` lines and to ``--override`` values for ``set_env`` in
    both formats. TOML tables carry the marker in its own ``marker`` field, so their values take ``;``, quotes and
    backslashes literally. In the line syntax:

    - write a literal semicolon as ``\;`` so it is not parsed as a marker separator; in an INI file,
      ``C:\tools\\;C:\bin`` sets ``C:\tools\;C:\bin``,
    - a ``;`` inside balanced quotes stays in the value, and so do the quotes,
    - ``\"`` does not close a quote, while ``\\"`` does, so ``"C:\tools;C:\bin\\"`` is one value.
    - a line ends at LF, CRLF or CR; another separator, such as U+2028 or a form feed, is part of the value.

    Available markers include ``sys_platform``, ``os_name``, ``platform_machine``, ``platform_system``,
    ``python_version``, ``implementation_name``, and others as defined in PEP-508.

    For conditional settings that should differ per target Python environment (e.g., based on Python version), use
    tox's :ref:`conditional settings <conditional-settings>` mechanism with environment factors instead.

    .. _set-env-resolution:

    **How tox resolves set_env**

    ``set_env`` differs from every other key: tox reads its structure when it loads the environment, and substitutes each
    value only when it reads that value. These rules follow from that and hold for both TOML and INI:

    1. ``{env:KEY}`` in a value sees every key the environment's ``set_env`` ends up with, whether the key comes from the
       same table, an included section, or an environment file. It falls back to the host variable only when no
       ``set_env`` key matches, see :ref:`environment variable substitutions`.
       If a substitution defaults to an assignment, as in ``{env:LINES:TITLE={env:NOTES}}``, line breaks and
       semicolons in ``NOTES`` stay in ``TITLE``.
    2. A value that refers to its own key, ``PATH = {env:PATH}{:}/extra``, reads the host variable.
    3. Including another section's ``set_env`` behaves as if you wrote its lines in place. In INI that is
       ``{[section]set_env}``; in TOML it is ``{ replace = "ref", of = [...] }``. The included values resolve in the
       including environment, so ``{env_name}`` and ``{posargs}`` refer to that environment. Naming an environment whose
       section has no ``set_env`` of its own includes the lines that environment inherits. When tox has to read
       that environment's ``set_env`` to include it (an inherited or overridden one, or the TOML string form
       ``"{[env.NAME]set_env}"``), each value arrives as that environment holds it, even one containing a line
       separator.
    4. When two lines set the same key, a key written directly in a ``set_env`` wins over the same key from an included
       section, and a later included section wins over an earlier one. The rule applies again inside every included
       section. If an INI section and a ``file|`` entry both supply a key, the one listed later wins. In the TOML list
       form, the later entry wins.
    5. A ``{ replace = "env" }`` table resolves like the ``{env:...}`` string it stands for, so rule 1 applies to it too.
    6. A section that includes itself, directly or through other sections, a TOML ``ref`` that refers to itself, and
       values that refer to each other (``A = {env:B}``, ``B = {env:A}``) fail the environment with an error that names
       the chain.
    7. A substitution in an INI key, such as ``LABEL_{env_name} = {env:LABEL}``, resolves while tox reads the structure.
       Its value resolves when read, as it does with a literal key. A key that expands to ``=`` or a line separator
       fails with an error.

    .. tab:: TOML

        .. code-block:: toml

           [tool.tox.env.base]
           set_env = { BASE = "/opt/app", DATA = "{env:BASE}/data", LOGS = { replace = "env", name = "BASE" } }

           [tool.tox.env.integration]
           set_env = { replace = "ref", of = ["tool", "tox", "env", "base", "set_env"] }

    .. tab:: INI (deprecated)

        .. code-block:: ini

           [base]
           set_env =
               BASE = /opt/app
               DATA = {env:BASE}/data

           [testenv:integration]
           set_env =
               {[base]set_env}
               EXTRA = 1

    Both forms set ``DATA`` to ``/opt/app/data`` in ``integration``, whatever ``BASE`` holds on the host. See
    :ref:`howto-share-set-env` for recipes and :ref:`set-env-two-phases` for the reasoning.

    .. note::

       Earlier releases resolved values pulled in with ``{[section]set_env}`` and ``{ replace = "env" }`` tables before
       the other keys existed, so they read the host variable. A nested section could override the section that
       included it, and cycles failed with a traceback or "could not find python interpreter".

    .. note::

       Changing installer-relevant environment variables via ``set_env`` (e.g. ``PIP_INDEX_URL``,
       ``PIP_EXTRA_INDEX_URL``) invalidates the install cache and triggers a reinstall on the next
       run. Only variables known to affect package resolution are tracked; cosmetic or performance
       variables such as ``PIP_TIMEOUT`` or ``PIP_VERBOSE`` do not affect the cache.
       Plugin-based installers (e.g. ``tox-uv``) extend this list with their own
       resolution-affecting variables.

    More environment variable-related information
    can be found in :ref:`environment variable substitutions`.

.. _injected-environment-variables:

Injected environment variables
------------------------------

tox automatically injects several environment variables into the test environment when running commands. These are
always set regardless of the ``pass_env`` or ``set_env`` configuration and cannot be overridden by the user.

.. list-table::
    :widths: 30 70
    :header-rows: 1

    - - Variable
      - Description
    - - ``TOX_ENV_NAME``
      - The name of the current tox environment (e.g. ``3.12``, ``lint``).
    - - ``TOX_WORK_DIR``
      - The tox working directory (by default ``.tox`` under the project root).
    - - ``TOX_ENV_DIR``
      - The directory of the current tox environment (e.g. ``.tox/3.12``).
    - - ``PYTHONIOENCODING``
      - Always set to ``utf-8`` to ensure consistent encoding for standard I/O.
    - - ``PIP_USER``
      - Always set to ``0`` to prevent pip from attempting ``--user`` installs inside virtualenvs, which would fail
        because user site-packages aren't visible. Only set when using ``virtualenv``\-based environments.
    - - ``TOX_PACKAGE``
      - The path(s) to the built package artifact(s), joined by ``os.pathsep`` if there are multiple. Only set in run
        environments where a package has been built. See :ref:`howto-reference-built-package` for usage examples.
    - - ``VIRTUAL_ENV``
      - The path to the virtual environment directory. Only set when using ``virtualenv``\-based environments (the
        default).
    - - ``__TOX_ENVIRONMENT_VARIABLE_ORIGINAL_CI``
      - The value of the ``CI`` environment variable from the host. Only set when the ``CI`` variable is present in the
        host environment.

.. note::

    In tox 3, ``TOX_PARALLEL_ENV`` was injected during parallel runs. This variable is **no longer injected** in tox 4.

.. conf::
    :keys: parallel_show_output
    :default: False
    :version_added: 3.7

    If set to ``True`` the content of the output will always be shown  when running in parallel mode.

.. conf::
    :keys: recreate
    :default: False
    :version_added: 0.9

    Always recreate virtual environment if this option is true, otherwise leave it up to tox.

    This also applies to the :ref:`provision_tox_env`, except that ``--no-recreate-provision`` keeps it regardless of
    this setting.

.. conf::
    :keys: allowlist_externals
    :default: <empty list>
    :version_added: 1.5

    Each line specifies a command name (in glob-style pattern format) which can be used in the commands section even if
    it's located outside of the tox environment. For example: if you use the unix *rm* command for running tests you can
    list ``allowlist_externals=rm`` or ``allowlist_externals=/usr/bin/rm``. If you want to allow all external
    commands you can use ``allowlist_externals=*`` which will match all commands (not recommended).

    tox automatically allows programs in the environment's executable directories. It checks the directory containing
    the program, so a Python interpreter linked into that directory also qualifies. Programs outside those directories
    need a matching entry in this setting.

.. conf::
    :keys: labels
    :default: <empty list>
    :ref_suffix: env
    :version_added: 4.0

    A list of labels to apply for this environment. For example:

     .. tab:: TOML

        .. code-block:: toml

           [tool.tox.env_run_base]
           labels = ["test", "core"]
           [tool.tox.env.flake8]
           labels = ["mypy"]

     .. tab:: INI (deprecated)

        .. code-block:: ini

           [testenv]
           labels = test, core
           [testenv:flake8]
           labels = mypy

Execute
=======

.. conf::
    :keys: suicide_timeout
    :default: 0.0
    :version_added: 3.15.2

     When an interrupt is sent via Ctrl+C or the tox process is killed with a SIGTERM, a SIGINT is sent to all foreground
     processes. The :ref:`suicide_timeout` gives the running process time to cleanup and exit before receiving (in some
     cases, a duplicate) SIGINT from tox.

.. conf::
    :keys: interrupt_timeout
    :default: 0.3
    :version_added: 3.15

     When tox is interrupted, it propagates the signal to the child process after :ref:`suicide_timeout` seconds. If the
     process still hasn't exited after :ref:`interrupt_timeout` seconds, its sends a SIGTERM.

.. conf::
    :keys: terminate_timeout
    :default: 0.2
    :version_added: 3.15

     When tox is interrupted, after waiting :ref:`interrupt_timeout` seconds, it propagates the signal to the child
     process, waits :ref:`interrupt_timeout` seconds, sends it a SIGTERM, waits :ref:`terminate_timeout` seconds, and
     sends it a SIGKILL if it hasn't exited.

Run
===

.. conf::
    :keys: base
    :default: testenv
    :version_added: 4.0.0

    Inherit missing keys from these sections.

.. conf::
    :keys: runner
    :default:
    :version_added: 4.0.0

    The tox execute used to evaluate this environment. Defaults to Python virtual environments, however may be
    overwritten by plugins. Set to ``virtualenv-pep-723`` to use inline script metadata (see :ref:`script`).
    A substitution such as ``runner = "{env:RUNNER:virtualenv}"`` can read :ref:`set_env` to select the runner.
    Commands receive the selected runner's environment variables, including ``VIRTUAL_ENV`` for ``virtualenv``.

    With ``tox-uv`` installed, use a conditional replacement in TOML to select a runner by factor:

    .. code-block:: toml

        env_list = ["py", "py-pre"]

        [env_run_base.runner]
        replace = "if"
        condition = "factor.pre"
        then = "uv-venv-runner"
        else = "virtualenv"

.. conf::
    :keys: script
    :default: <empty string>
    :version_added: 4.52

    Path to a Python script with :PEP:`723` inline metadata, relative to :ref:`tox_root`. Only available when
    ``runner = virtualenv-pep-723``. The script's ``requires-python`` and ``dependencies`` fields drive the environment's
    Python version and installed packages. ``commands`` defaults to running the script with ``{posargs}`` forwarded, but
    can be overridden. See :ref:`pep723-explanation` for details.

    .. tab:: TOML

        .. code-block:: toml

            [env.check]
            runner = "virtualenv-pep-723"
            script = "tools/check.py"

    .. tab:: INI (deprecated)

        .. code-block:: ini

            [testenv:check]
            runner = virtualenv-pep-723
            script = tools/check.py

.. conf::
    :keys: description
    :default: <empty string>
    :version_added: 2.7

    A short description of the environment, this will be used to explain the environment to the user upon listing
    environments.

.. conf::
    :keys: depends
    :default: <empty list>
    :version_added: 3.7

    Environments that must run before this one. An entry such as ``lint-[ab]`` matches only that environment if it is
    selected for the run. Otherwise, tox treats the entry as a :py:mod:`fnmatch` pattern.

    - ``*`` matches everything (e.g. ``3.*`` matches ``3.12``, ``3.13``, ``3.14``)
    - ``?`` matches any single character (e.g. ``py?`` matches ``py3`` but not ``py314``)
    - ``[seq]`` matches any character in *seq* (e.g. ``lint-[ab]`` matches ``lint-a`` and ``lint-b``)
    - ``[!seq]`` matches any character not in *seq*

    .. tab:: TOML

       .. code-block:: toml

          [env.coverage]
          depends = ["3.*"]

    .. tab:: INI (deprecated)

       .. code-block:: ini

          [testenv:coverage]
          depends = 3.*

    For a run with ``3.12``, ``3.13``, ``3.14``, and ``coverage``, all three Python environments run before ``coverage``.
    Adding ``3.15`` to the run includes it in the dependency. An environment never depends on itself.
    If the selected environments form a dependency cycle, tox reports the environments in the cycle and stops.

    .. warning::

       ``depends`` does not pull in dependencies into the run target, for example if you select ``3.13,3.12,coverage``
       via the ``-e`` tox will only run those three (even if ``coverage`` may specify as ``depends`` other targets too -
       such as ``3.13, 3.12, 3.11``). This is solely meant to specify dependencies and order in between a target run
       set.

.. conf::
    :keys: extra_setup_commands
    :default: <empty list>
    :version_added: 4.37

    Commands to execute after the setup phase (dependencies and package installation) but before test commands.
    These commands run during the ``--notest`` phase, making them useful for separating environment setup from
    test execution. All evaluation and configuration logic applies from :ref:`commands`.

    This is particularly useful when you want to use ``tox run --notest`` to set up the environment and install
    additional tools or perform setup tasks, while keeping the actual test execution separate.

    For example, to install pre-commit hooks during the setup phase:

    .. tab:: TOML

       .. code-block:: toml

          [tool.tox.env_run_base]
          deps = ["pre-commit"]
          extra_setup_commands = [
            ["pre-commit", "install-hooks"],
          ]
          commands = [
            ["pre-commit", "run", "--all-files"],
          ]

    .. tab:: INI (deprecated)

       .. code-block:: ini

          [testenv]
          deps = pre-commit
          extra_setup_commands = pre-commit install-hooks
          commands = pre-commit run --all-files

    When running ``tox run --notest``, the environment will be created, dependencies installed, and
    ``extra_setup_commands`` executed, but ``commands`` will be skipped. When running ``tox run`` without
    ``--notest``, all commands including ``extra_setup_commands`` will execute.

.. conf::
    :keys: recreate_commands
    :default: <empty list>
    :version_added: 4.42

    Commands to run before the environment directory is removed during recreation (``tox run -r``). These commands
    execute inside the existing environment, so tools installed there are available. Useful for cleaning external caches
    managed by tools like pre-commit. Failures are logged as warnings but never block recreation.

    .. tab:: TOML

       .. code-block:: toml

          [env_run_base]
          deps = ["pre-commit"]
          recreate_commands = [["{env_python}", "-Im", "pre_commit", "clean"]]

    .. tab:: INI (deprecated)

       .. code-block:: ini

          [testenv]
          deps = pre-commit
          recreate_commands = {env_python} -Im pre_commit clean

    These commands do **not** run on first creation, on re-runs without ``-r``, or when the environment directory is a
    symlink or Windows junction, which tox removes without following it.

.. conf::
    :keys: commands_pre
    :default: <empty list>
    :version_added: 3.4

    Commands to run before running the :ref:`commands`. All evaluation and configuration logic applies from
    :ref:`commands`.

.. conf::
    :keys: commands
    :default: <empty list>
    :version_added: 0.5

    The commands to be called for testing. Only execute if :ref:`commands_pre` succeed. Each line is interpreted as one
    command; however a command can be split over multiple lines by ending the line with the ``\`` character.

    Commands will execute one by one in sequential fashion until one of them fails (their exit code is non-zero) or all
    of them succeed. The exit code of a command may be ignored (meaning they are always considered successful) by
    prefixing the command with a dash (``-``) - this is similar to how ``make`` recipe lines work. The outcome of the
    environment is considered successful only if all commands (these + setup + teardown) succeeded (exit code ignored
    via the ``-`` or success exit code value of zero).

    .. note::

       The virtual environment binary path (see :ref:`env_bin_dir`) is prepended to the ``PATH`` environment variable,
       meaning commands will first try to resolve to an executable from within the virtual environment, and only after
       that outside of it. Therefore ``python`` translates as the virtual environments ``python`` (having the same
       runtime version as the :ref:`base_python`), and ``pip`` translates as the virtual environments ``pip``.

    .. note::

        ``shlex`` POSIX-mode quoting rules are used to split the command line into arguments on all
        supported platforms as of tox 4.4.0.

        The backslash ``\`` character can be used to escape quotes, whitespace, itself, and
        other characters (except on Windows, where a backslash in a path will not be interpreted as an escape).
        Unescaped single quote will disable the backslash escape until closed by another unescaped single quote.
        On Windows, UNC and extended-length prefixes retain both leading backslashes, including in quoted paths and
        option values such as ``--source=\\server\share``. Quote paths containing spaces:

        .. code-block:: ini

            [testenv]
            commands = xcopy "\\server\share\file name.txt" .

        On Windows, ``.bat`` and ``.cmd`` commands run through ``cmd.exe``, so tox quotes their arguments for that
        parser. A batch file reading raw ``%1`` can see surrounding quotes for arguments that need them.

        tox pastes string settings and environment values into the command text before splitting it. Unquoted values
        containing spaces split into arguments. A substitution within a quoted argument stays in that argument, even
        if the value contains quotes or backslashes:

        .. code-block:: ini

            [vars]
            source = {tox_root}/source tree
            common_source = {[vars]source}/common

            [testenv]
            commands = python -c 'import sys; print(sys.argv[1])' "--source={[vars]common_source}"

        Quotes stored in a ``[vars]`` value remain part of that value when substituted into a quoted argument.
        Unquoted substitutions still follow ``shlex`` quoting rules.

        Inside an unquoted or double-quoted path, double backslashes escape one backslash. Single-quoted text is
        literal; TOML argument arrays bypass command-line splitting. Escape a quote or wrap it in the other quote type to
        pass it literally: ``\"value\"`` and ``'"value"'`` both pass ``"value"``.

        For more details, please see :doc:`shlex parsing rules <python:library/shlex>`.

    .. note::

      On POSIX, tox resolves a relative inline script from :ref:`change_dir` (``{tox_root}`` by default). Use an absolute
      path to select the same script across platforms: write ``{tox_root}{/}path{/}to{/}my_script`` instead of
      ``path/to/my_script``. For platform-specific scripts, see :ref:`platform-specification`. On Windows, tox looks up a
      bare script name such as ``make.bat`` in the ``PATH`` entries only, never in the current directory, so write
      ``{tox_root}{/}make.bat``.

.. conf::
    :keys: commands_post
    :default: <empty list>
    :version_added: 3.4

    Commands to run after running the :ref:`commands`. Execute regardless of the outcome of both :ref:`commands` and
    :ref:`commands_pre`. All evaluation and configuration logic applies from :ref:`commands`.

.. conf::
    :keys: interrupt_post_commands
    :default: false

    Wait for :ref:`commands_post` to finish after :kbd:`Ctrl-C` or, on Unix, ``SIGTERM``. This gives you time to stop a
    container or remove a fixture database. A second interrupt stops cleanup too.

    By default an interrupt stops the environment at once, and :ref:`commands_post` does not run.

.. conf::
    :keys: change_dir, changedir
    :default: {tox_root}
    :version_added: 0.5

    tox runs test commands in this directory and creates it if needed. If creation fails, tox reports the path and the
    operating system error. The environment fails with exit code 1 before any test commands run.

.. conf::
    :keys: args_are_paths
    :default: True
    :version_added: 0.5

    When true, tox rewrites a relative positional argument that names an existing file or directory to keep it pointing
    at the same entry after the command changes to :ref:`change_dir`. If the rewrite makes an argument start with ``-``
    when it did not before, or turns a path such as ``.`` or ``../billing`` into a bare name, tox prefixes ``./``
    (``.\\`` on Windows): ``pip install .`` run from a ``billing`` folder inside :ref:`change_dir` becomes ``pip install
    ./billing``, not a package index lookup of ``billing``.

    An argument that starts with ``-``, such as ``-m`` or ``--config=a.cfg``, or that contains ``://``, such as
    ``https://example.com/a.whl``, stays as typed even if the start directory has an entry spelled the same. Pass
    ``./-m`` when you mean a file of that name. On POSIX, a ``..`` after a directory link names the parent of the link's
    target, as it does for the operating system: with ``current`` linking to ``releases/42``, ``current/../a.py`` keeps
    naming ``releases/a.py``.

    For ``tox exec`` or a command whose program comes from ``{posargs}``, tox leaves a bare first value such as
    ``python`` for ``PATH`` lookup. When these positional arguments start with the ``-`` or ``!`` exit code prefix, as in
    ``tox exec -- - python``, the first value is the one after the prefix. It also leaves a bare executable first
    positional value unchanged because wrappers such as ``env {posargs}`` may run it as a program. This also applies when
    the command uses that value as data. Pass ``./python`` when you mean a file in the start directory. An empty
    positional argument stays empty.
    If a wrapper runs a later positional value as a program, set ``args_are_paths = false``.

.. conf::
    :keys: ignore_errors
    :default: False
    :version_added: 2.0

    When executing the commands keep going even if a sub-command exits with non-zero exit code. The overall status will
    be "commands failed", i.e. tox will exit non-zero in case any command failed. It may be helpful to note that this
    setting is analogous to the ``-k`` or ``--keep-going`` option of GNU Make.

.. conf::
    :keys: commands_retry
    :default: 0
    :version_added: 4.41

    Number of times to retry a failed command before giving up. A value of ``N`` means each command can be attempted up
    to ``N + 1`` times total. Applies to :ref:`commands_pre`, :ref:`commands`, and :ref:`commands_post`. Commands
    prefixed with ``-`` (ignore exit code) are never retried since their failures are already ignored. A negative value
    is an error. :ref:`tox exec <tox-exec>` runs its command once whatever this is set to.

    .. tab:: TOML

       .. code-block:: toml

          [env_run_base]
          commands_retry = 2
          commands = [["pytest", "tests"]]

    .. tab:: INI (deprecated)

       .. code-block:: ini

          [testenv]
          commands_retry = 2
          commands = pytest tests

.. conf::
    :keys: ignore_outcome
    :default: False
    :version_added: 2.2

    If set to true a failing result of this test environment will not make tox fail (instead just warn). :ref:`tox exec
    <tox-exec>` exits with its command's exit code whatever this is set to.

.. conf::
    :keys: fail_fast
    :default: False
    :version_added: 4.36.0

    If set to true, tox will stop executing remaining environments when this environment fails. This can also be
    enabled globally via the ``--fail-fast`` (``-x``) CLI flag. The behavior respects :ref:`ignore_outcome` --
    environments with ``ignore_outcome = true`` will not trigger fail-fast even if they fail.

.. conf::
    :keys: skip_install
    :default: False
    :version_added: 1.9

    Skip installation of the package. This can be used when you need the virtualenv management but do not want to
    install the current package into that environment. To also skip dependency installation at runtime, use the
    ``--skip-env-install`` CLI flag (see :ref:`skip-env-install`).

.. conf::
    :keys: package_env
    :default: {package_env}
    :version_added: 4.0.0
    :ref_suffix: env

    Name of the virtual environment used to create a source distribution from the source tree for this environment.

.. conf::
    :keys: package_tox_env_type
    :version_added: 4.0.0
    :default: virtualenv-pep-517

    tox package type used to package.

.. _packaging-env-config:

Packaging environment configuration
===================================

Packaging environments (such as ``.pkg`` and ``.pkg-cpython314``) are tox environments used to build your project's
package. Unlike run environments, packaging environments do **not** inherit from the ``env_run_base`` table (TOML) or
``[testenv]`` section (INI). This is intentional — test environment settings often conflict with packaging settings.

Instead, packaging environments inherit from the ``env_pkg_base`` table (TOML) or ``[pkgenv]`` section (INI). This
allows you to define common packaging settings in one central place, while still overriding them for specific packaging
environments when needed.

.. tab:: TOML

    .. code-block:: toml

       [env_pkg_base]
       pass_env = ["PKG_CONFIG", "PKG_CONFIG_PATH", "PKG_CONFIG_SYSROOT_DIR"]

       [env.".pkg-cpython311"]
       pass_env = ["PKG_CONFIG", "PKG_CONFIG_PATH", "PKG_CONFIG_SYSROOT_DIR", "IS_311"]

.. tab:: INI (deprecated)

    .. code-block:: ini

       [pkgenv]
       pass_env =
           PKG_CONFIG
           PKG_CONFIG_PATH
           PKG_CONFIG_SYSROOT_DIR

       [testenv:.pkg-cpython311]
       pass_env =
           {[pkgenv]pass_env}
           IS_311 = yes

.. note::

    Specific packaging environments are defined under ``[testenv:.pkg]`` and **not** ``[pkgenv:.pkg]``. The ``[pkgenv]``
    section (or ``env_pkg_base`` in TOML) serves only as the base/fallback for settings shared across all packaging
    environments.

.. versionchanged:: 4.2

    Packaging environments now inherit from the ``[pkgenv]`` / ``env_pkg_base`` section.

.. _python-options:

Python options
==============

.. conf::
    :keys: base_python, basepython
    :default: <{env_name} python factor> or <python version of tox>
    :version_added: 0.5

    Name or path to a Python interpreter which will be used for creating the virtual environment, first one found wins.
    This determines in practice the Python for what we'll create a virtual isolated environment. Use this to specify the
    Python version for a tox environment. If not specified, the virtual environments factors (e.g. name part) will be
    used to automatically set one. For example, ``py310`` means ``python3.10``, ``py3`` means ``python3`` and ``py``
    means ``python``. An interpreter prefix and a dotted version joined by a dash, such as ``pypy-3.10`` or
    ``cpython-3.13t``, form one factor, so ``pypy-3.10-lint`` uses ``pypy3.10`` and ``tests-cpython-3.13`` uses
    ``3.13``. If the name does not match this pattern, :ref:`default_base_python` is consulted, and if that is also not
    set, the same Python version tox is installed into will be used.
    An explicitly configured empty value fails during configuration. Empty entries in a list are ignored when another
    interpreter remains. A malformed version constraint such as ``cpython==x`` fails during configuration, including
    when it comes from :ref:`default_base_python`.
    tox resolves a relative path with a directory part, such as ``tools/python``, against :ref:`tox_root`, including
    when tox starts elsewhere with ``-c``. A bare name such as ``python3`` is looked up as an interpreter name. On
    Windows, use an absolute path for an interpreter on another drive.
    A base interpreter ending with ``t`` means that only free threaded Python implementations are accepted.
    When the environment name specifies an implementation (such as ``pypy39``), validation compares it with the
    interpreter's reported implementation without regard to case. Version and build constraints still apply.

    The preferred naming convention is ``N.M`` (e.g. ``3.14``, ``3.13``) rather than ``pyNMM`` (e.g. ``py314``,
    ``py313``). The dotted form is clearer, avoids ambiguity for Python versions >= 3.10, and reads more naturally in
    environment lists and CI output.

    .. warning::

       Any factor matching the pattern ``2.N`` or ``3.N`` (where N is one or more digits) is treated as a Python
       version specifier. This means non-Python versions like ``2.16`` in an environment name such as
       ``unit-py3.10-2.16`` will conflict with the ``py3.10`` factor. To avoid this, prefix non-Python version numbers
       (e.g. ``ac2.16``), or set :ref:`ignore_base_python_conflict` to ``true``.

    .. versionadded:: 4.46

        You can append a CPU architecture (ISA) suffix to constrain the interpreter to a specific machine type. The
        architecture is derived from :func:`python:sysconfig.get_platform` and normalized by :pypi:`virtualenv` (e.g.
        ``amd64`` becomes ``x86_64``, ``aarch64`` becomes ``arm64``). Examples:

        - ``cpython3.12-64-arm64`` — CPython 3.12, 64-bit, ARM
        - ``cpython3.13-64-x86_64`` — CPython 3.13, 64-bit, x86-64

        If the discovered interpreter's architecture does not match the requested one, tox raises a failure, just as it
        does for version mismatches. This is useful on machines with multi-architecture support (e.g. Apple Silicon
        running both ``arm64`` and ``x86_64`` via Rosetta, or Linux with ``aarch64`` and ``x86_64`` via ``qemu-user``).

    .. versionchanged:: 3.1

         After resolving this value if the interpreter reports back a different version number than implied from the name
         a warning will be printed by default. However, if :ref:`ignore_basepython_conflict` is set, the value is
         ignored and we force the :ref:`base_python` implied from the factor name.

    .. note::

       Leaving this unset will cause an error if the package under test has a different Python requires than tox itself
       and tox is installed into a Python that's not supported by the package. For example, if your package requires
       Python 3.10 or later, and you install tox in Python 3.9, when you run a tox environment that has left this
       unspecified tox will use Python 3.9 to build and install your package which will fail given it requires 3.10.

.. conf::
    :keys: default_base_python
    :default: <python version of tox>
    :version_added: 4.42

    Fallback Python interpreter used when the environment name contains no Python factor and no explicit
    :ref:`base_python` is set. Accepts a list of specifications -- the first one found wins. This provides a way to
    pin a default Python version for reproducibility across different machines without conflicting with ``pyXY``
    factor-named environments. Relative interpreter paths follow the same rules as :ref:`base_python`.

    The resolution order for an environment's Python interpreter is:

    1. Python factor extracted from the environment name (e.g. ``3.13``, ``py313``)
    2. Explicit :ref:`base_python` setting on the environment
    3. :ref:`base_python_file` — read from a version file
    4. ``default_base_python`` (this setting)
    5. The Python running tox (``sys.executable``)

    .. tab:: TOML

        .. code-block:: toml

            [env_run_base]
            default_base_python = ["3.14", "3.13"]

    .. tab:: INI (deprecated)

        .. code-block:: ini

            [testenv]
            default_base_python = 3.14, 3.13

.. conf::
    :keys: base_python_file
    :default: <empty string>
    :version_added: 4.51

    A path to a file containing the Python version to use for the environment (e.g. ``.python-version``). The first
    non-blank, non-comment line in the file is used as the Python version specifier. This is useful for tool
    environments (such as ``mypy`` or ``coverage``) where you want a single source of truth for the default Python
    version without hardcoding it in the tox configuration.

    This option is only consulted when :ref:`base_python` is not explicitly set **and** the environment name does not
    contain a Python factor (e.g. ``py314``). See :ref:`default_base_python` for the full resolution order.

    .. tab:: TOML

       .. code-block:: toml

          [env.mypy]
          base_python_file = [".python-version", ".python-version-default"]

    .. tab:: INI (deprecated)

       .. code-block:: ini

          [testenv:mypy]
          base_python_file = .python-version, .python-version-default

    That line must be a Python version specifier, such as ``3.13``, ``3.13.1``, ``pypy3.10`` or ``3.14t``. After the
    version, only a debug build flag (``d``, ``-dbg``), the bitness (``-64``) and a CPU architecture (``-arm64``) may
    follow, as in ``3.13-64-x86_64``. The architecture must be a common one, such as ``x86_64``, ``arm64`` or
    ``ppc64le``, or the machine tox runs on. Interpreter paths, program names such as ``python3-config``, PEP 440
    specifiers such as ``>=3.12`` and the ``system`` keyword are rejected.
    A version line may contain at most 1024 characters. Comment and blank lines can be longer.

.. conf::
    :keys: env_site_packages_dir, envsitepackagesdir
    :constant:
    :version_added: 1.4.3

    The Python environments site package - where pure-python packages are installed (the purelib folder path).

.. conf::
    :keys: env_site_packages_dir_plat, envsitepackagesdir_plat
    :constant:
    :version_added: 4.42

    The Python environments platform-specific site package (the platlib folder path). On most platforms this is the same
    as :ref:`env_site_packages_dir`, but on some Linux distributions (Fedora, RHEL) platlib resolves to ``lib64`` instead
    of ``lib``.

.. conf::
    :keys: env_bin_dir, envbindir
    :constant:
    :version_added: 0.5

    The binary folder where console/gui scripts are generated during installation.

.. conf::
    :keys: env_python, envpython
    :constant:
    :version_added: 0.5

    The Python executable from within the tox environment.

.. conf::
    :keys: py_dot_ver
    :constant:
    :version_added: 4.0.10

    Major.Minor version of the Python interpreter in the tox environment (e.g., ``3.14``).

.. conf::
    :keys: py_impl
    :constant:
    :version_added: 4.0.10

    Name of the Python implementation in the tox environment in lowercase (e.g., ``cpython``, ``pypy``).

.. conf::
    :keys: py_free_threaded
    :constant:
    :version_added: 4.26

    ``True`` if the Python interpreter in the tox environment is a free-threaded CPython build,
    else ``False``.

.. conf::
    :keys: py_debug
    :constant:
    :version_added: 4.57

    ``True`` if the Python interpreter in the tox environment is a debug (``Py_DEBUG``) build,
    else ``False``.

Python run
==========

.. conf::
    :keys: dependency_groups
    :default: <empty list>
    :version_added: 4.22

    A list of names of dependency groups (as defined by :pep:`735`) to install into this Python environment. The
    installation will happen before installing the package or any of its dependencies. Clearing the list recreates the
    environment if the previously selected groups supplied requirements.

    A self-reference such as ``demo_pkg[extra_1]`` expands the project's ``optional-dependencies``. Project and extra
    names ignore case and treat each run of ``-``, ``_``, or ``.`` as ``-``. This example resolves to ``pytest>=8``:

    .. code-block:: toml

        [project]
        name = "demo-pkg"

        [project.optional-dependencies]
        extra_1 = ["pytest>=8"]

        [dependency-groups]
        test = ["Demo.Pkg[extra-1]"]

    Dependency groups can only expand extras listed in ``[project.optional-dependencies]``. If the build backend
    supplies an extra dynamically, remove the self-reference from the group and select the extra with :ref:`extras` in
    environments that install the project's dependencies. To keep the requirements in a group, list them there directly.

    A marker on the self-reference applies to every requirement it expands to, so with
    ``"demo-pkg[extra-1]; sys_platform == 'win32'"`` the group resolves to ``pytest>=8; sys_platform == "win32"``.

    A requirement on the project's name with a version or a URL, such as ``demo-pkg==1.0`` or
    ``demo-pkg @ https://example.com/demo_pkg-1.0-py3-none-any.whl``, names a release instead of the checkout. It is
    not a self-reference: tox passes it to the installer as written, extras included.

    For example:

     .. tab:: TOML

        .. code-block:: toml

           [dependency-groups]
           test = [
              "pytest>=8",
           ]

           [tool.tox.env_run_base]
           dependency_groups = [
             "test",
           ]

     .. tab:: INI (deprecated)

        .. code-block:: ini

         [testenv]
         dependency_groups =
             test

        .. code-block:: toml

           [dependency-groups]
           test = [
              "pytest>=8",
           ]

.. conf::
    :keys: pylock
    :default: <empty string>
    :version_added: 4.44

    Path to a :pep:`751` ``pylock.toml`` lock file to install locked dependencies from. Mutually exclusive with
    :ref:`deps`. If the lock file sets ``requires-python``, the target Python version must satisfy it. If it lists
    ``environments``, the target must match at least one marker. tox stops before installing packages if either check
    fails.

    For each package, tox checks ``requires-python`` and evaluates environment markers against the target
    Python interpreter and the configured :ref:`extras` and :ref:`dependency_groups`. tox converts each match to a pip
    requirement and installs it with ``--no-deps``. The path is resolved relative to the
    :ref:`package_root` (or :ref:`tox_root` if no package root is configured). Change detection is automatic: adding,
    removing, or changing packages triggers environment recreation as needed. See :ref:`pylock-explanation` for details.

    tox rejects whitespace or control characters in archive and VCS fields written to pip's requirements file, as well
    as hash tokens. Values pip expands from ``${VAR}`` references in those fields must also omit the URL fragment
    delimiter (``#``).

    For example:

     .. tab:: TOML

        .. code-block:: toml

           [tool.tox.env_run_base]
           pylock = "pylock.toml"

     .. tab:: INI (deprecated)

        .. code-block:: ini

         [testenv]
         pylock = pylock.toml

.. conf::
    :keys: deps
    :default: <empty list>
    :version_added: 0.5

    Python dependencies. Installed into the environment prior to project after environment creation, but
    before package installation. All installer commands are executed using the :ref:`tox_root` as the current working
    directory. Each value must be one of:

    - a Python dependency as specified by :pep:`440`,
    - a `requirement file <https://pip.pypa.io/en/stable/user_guide/#requirements-files>`_ when the value starts with
      ``-r`` (followed by a file path or URL),
    - a `constraint file <https://pip.pypa.io/en/stable/user_guide/#constraints-files>`_ when the value starts with
      ``-c`` (followed by a file path or URL).

    You can use ``=`` before a path with spaces, as in ``--requirement=my req.txt``. Quote the path if it contains
    a space followed by a dash, as in ``--find-links="build - wheels"``. Also quote paths with spaces after the first
    option on a line, as in ``--find-links=wheels --requirement="my req.txt"``.

    In ``deps``, a relative ``--find-links`` path starts at :ref:`tox_root`, including when the same line contains
    ``-r`` or ``-c``. For example, ``--find-links "wheels" -r requirements/test.txt`` uses ``{tox_root}/wheels``.

    A requirement or constraint file written as a ``scheme://`` URL must use the ``http``, ``https`` or ``file`` scheme.
    tox rejects other schemes, such as ``ftp://`` or ``git+https://``, before reading the file. A value without ``://``,
    such as ``ftp:host/c.txt``, is read as a file path.

    A referenced requirements file may use pip's per-requirement ``--config-settings`` (``-C``) option. Put the option
    in that file, on the requirement line; it is not supported on a ``deps`` entry itself.

    In a requirements file, ``--hash`` takes a lowercase algorithm name and a full hex digest. tox accepts ``sha256``,
    ``sha384``, and ``sha512`` digests in either case or mixed case. tox compares digests in lowercase when deciding whether
    to reinstall dependencies. pip verifies the digest against the artifact. If you pin pip with ``VIRTUALENV_PIP``, use
    `pip 24.2 or newer <https://pip.pypa.io/en/stable/news/#v24-2>`_ for case-insensitive hash verification.

    tox rejects requirement and constraint files larger than 10 MiB. For HTTP(S) files, it checks a 120-second deadline
    between response body reads. A server that sends HTTP framing bytes slowly can delay the check.

    An HTTP(S) requirement or constraint URL may carry a user name and password, as in
    ``-r https://ci:${REQUIREMENTS_TOKEN}@example.com/requirements.txt``. tox sends them as HTTP basic authentication
    and does not resend them when the server redirects.

    A substitution inside a dependency or option entry cannot add a requirements-file line. tox refuses a line break in
    that value, or a backslash at the end of a substituted line, before starting pip. A partial substitution also cannot
    add, remove, or split parsed pip option tokens. This includes ``${VAR}`` expansion, and a substitution nested in the
    default of another, such as ``{env:PORT}`` in ``{env:OPTS:--trusted-host host:{env:PORT}}``. tox still accepts
    options written on the same line in the configuration. A substitution alone in its entry, such as
    ``{[testenv]deps}``, can still supply multiple requirements. A path reference such as ``{change_dir}``, or one entry
    of a referenced list, stays a single requirement, so tox refuses a line break within it. tox also refuses a globbed
    requirement path containing a line break or ending in a backslash.

    pip installs a ``pip install`` argument from a local directory when it contains a path separator, and from an
    archive when it ends in an archive suffix such as ``.zip``, even when it starts with a project name. tox refuses a
    named requirement whose version would make pip do that, such as ``setuptools===x/../build`` or
    ``setuptools==1.0+x.zip``, in :ref:`deps`, :ref:`requires`, packaging environment dependencies and ``--force-dep``.
    Write a local path or URL as its own entry, or as a direct reference (``name @ file:///path``), instead.

    tox expands ``${NAME}`` written in dependency entries and referenced requirement or constraint files from the
    installer environment. Add a host variable to :ref:`pass_env` (unless :ref:`disallow_pass_env` excludes it), or
    define it with :ref:`set_env`, to make it available. Otherwise the reference stays unexpanded. The same rule applies
    to nested ``-r`` and ``-c`` files. A ``${OTHER}`` inside a variable's value stays literal.

    If you are only defining :pep:`508` requirements (aka no pip requirement files), you should use
    :ref:`dependency_groups` instead.

    For example:
     .. tab:: TOML

        .. code-block:: toml

           [tool.tox.env_run_base]
           deps = [
             "pytest>=8",
             "-r requirements.txt",
             "-c constraints.txt",
           ]

     .. tab:: INI (deprecated)

        .. code-block:: ini

         [testenv]
         deps =
             pytest>=7,<8
             -r requirements.txt
             -c constraints.txt

    .. note::

       :ref:`constraints` is the preferred way to specify constraints files since they will apply to package dependencies
       also.

.. conf::
    :keys: constraints
    :default: <empty list>
    :version_added: 4.28.0

    `Constraints files <https://pip.pypa.io/en/stable/user_guide/#constraints-files>`_ to use during package and
    dependency installation. Provided constraints files will be used when installing package dependencies and any
    additional dependencies specified in :ref:`deps`, but will not be used when installing the package itself.
    Each value must be a file path or an ``http``, ``https`` or ``file`` URL. A substitution within one value cannot add
    a line break, end a line with a backslash, or add a parsed pip option. tox still accepts options written on the same
    line in the configuration.
    Variable references inside these files follow the :ref:`deps` expansion rules.
    The file size and remote body deadline described under :ref:`deps` also apply.

.. conf::
    :keys: use_develop, usedevelop
    :default: false
    :version_added: 1.6

    Install the current package in development mode using :pep:`660`. This means that the package will
    be installed in-place and editable.

    .. note::

       ``package = editable`` is the preferred way to enable development/editable mode. See the details in :ref:`package`.

    .. note::

       PEP-660 introduced a standardized way of installing a package in development mode, providing the same effect as if
       ``pip install -e`` was used.

.. conf::
    :keys: package
    :version_added: 4.0

    Choose from ``wheel``, ``sdist``, ``sdist-wheel``, ``editable``, ``editable-legacy``, ``deps-only``,
    ``skip``, or ``external``. With :ref:`use_develop`, tox uses ``editable``. With :ref:`skip_install`, tox uses ``skip``.

    The default is ``sdist`` if :ref:`tox_root` or the core :ref:`package_root` contains ``pyproject.toml``,
    ``setup.py`` or ``setup.cfg``. Otherwise it is ``skip``. If ``tox_root`` lacks build files, set ``package``
    explicitly when resolving the build root requires settings registered during environment setup.

    When ``deps-only`` is selected, tox installs the package's dependencies (including any requested :ref:`extras`) but
    does **not** build or install the package itself. This is useful for environments that need the same dependencies as
    the package without the package, such as coverage combining, documentation building, or linting. For projects with
    static :pep:`621` metadata in ``pyproject.toml``, dependencies are read directly without creating a packaging
    environment. For dynamic dependencies or non-PEP-621 projects, the packaging environment is used to extract
    metadata.

    With ``deps-only``, ``--force-dep`` replaces the entire matching requirement from the package metadata. To keep an
    extra such as ``requests[socks]`` when pinning the version, pass ``--force-dep "requests[socks]==2.32.3"``.

    When ``sdist-wheel`` is selected, tox first builds a source distribution and then builds a wheel from that sdist
    (rather than directly from the source tree). This is useful for verifying that the sdist is complete and that the
    package can be correctly built from it — catching missing files or packaging errors early.

    When ``editable`` is selected and the build backend supports :pep:`660`, tox will use the standardized editable
    install mechanism. If the backend does not support :pep:`660`, tox will automatically fall back to
    ``editable-legacy`` mode (equivalent to ``pip install -e``) and print a message suggesting you make this setting
    explicit in your configuration. To ensure your backend supports the standardized method, verify it meets the minimum
    version requirement (e.g. ``setuptools>=64``).

.. conf::
    :keys: wheel_build_env
    :version_added: 4.0
    :default: <package_env>-<python-flavor-lowercase><python-version-no-dot>

    If :ref:`package` is set to ``wheel`` or ``sdist-wheel`` this will be the tox Python environment in which the wheel
    will be built. For ``sdist-wheel``, the sdist is first built in the :ref:`package_env` environment, then the wheel
    is built from the extracted sdist in this environment. The value is generated to be unique per Python flavor and
    version, and prefixed with :ref:`package_env` value.
    This is to ensure the target interpreter and the generated wheel will be compatible. If you have a wheel that can be
    reused across multiple Python versions set this value to the same across them (to avoid building a new wheel for
    each one of them).

.. conf::
    :keys: extras
    :version_added: 2.4
    :default: <empty list>

    A list of "extras" from the package to be installed. For example, ``extras = testing`` is equivalent to ``[testing]``
    in a ``pip install`` command. A dependency with the marker ``extra == "testing" or os_name == "nt"`` installs
    wherever you select ``testing``, and on Windows even when you leave ``extras`` empty.

    When tox installs the local package, a dependency on its own name can constrain its version. For example,
    ``demo[docs]>=2`` selects the local ``docs`` extra and requires the package being installed to be version 2 or later.
    If that requirement has a marker, the version constraint applies only when the marker matches the target environment.

    With :ref:`package` set to ``deps-only``, a self-reference in an extra can select another extra of the same package.
    A marker on that reference also applies to the dependencies selected through it.

.. _external-package-builder:

External package builder
========================

tox supports operating with externally built packages. External packages might be provided in two ways:

- explicitly via the :ref:`--installpkg <tox-run---installpkg>` CLI argument,
- setting the :ref:`package` to ``external`` and using a tox packaging environment named ``<package_env>_external`` (see
  :ref:`package_env`) to build the package. The tox packaging environment takes all configuration flags of a
  :ref:`python environment <python-options>`, plus the following:

tox rejects a wheel if a ``.dist-info`` metadata entry it reads declares more than 8 MiB uncompressed.

.. conf::
    :keys: deps
    :default: <empty list>
    :ref_suffix: external
    :version_added: 0.5

    Name of the Python dependencies as specified by :pep:`440`. Installed into the environment prior running the build
    commands. All installer commands are executed using the :ref:`tox_root` as the current working directory.

.. conf::
    :keys: commands
    :default: <empty list>
    :ref_suffix: external
    :version_added: 0.5

    Commands to run that will build the package. If any command fails the packaging operation is considered failed and
    will fail all environments using that package.

.. conf::
    :keys: ignore_errors
    :default: False
    :ref_suffix: external
    :version_added: 2.0

    When executing the commands keep going even if a sub-command exits with non-zero exit code. The overall status will
    be "commands failed", i.e. tox will exit non-zero in case any command failed. It may be helpful to note that this
    setting is analogous to the ``-k`` or ``--keep-going`` option of GNU Make.

.. conf::
    :keys: change_dir, changedir
    :default: {tox_root}
    :ref_suffix: external
    :version_added: 0.5

    Change to this working directory when executing the package build command. If the directory does not exist yet, it
    will be created (required for Windows to be able to execute any command).

.. conf::
    :keys: package_glob
    :default: {envtmpdir}{/}dist{/}*
    :version_added: 4.0

    This pattern selects the wheel or sdist to install. tox resolves a relative pattern against :ref:`tox_root`,
    including when it starts elsewhere with ``-c``. If the pattern matches zero or multiple files, tox stops packaging
    with an error.

Python virtual environment
==========================

.. conf::
    :keys: system_site_packages, sitepackages
    :default: False
    :version_added: 0.8

    Create virtual environments that also have access to globally installed packages. Note the default value may be
    overwritten by the ``VIRTUALENV_SYSTEM_SITE_PACKAGES`` environment variable. virtualenv applies it only when it
    creates the environment, so tox recreates an existing environment when the value changes.

    .. warning::

      In cases where a command line tool is also installed globally you have to make sure that you use the tool installed
      in the virtualenv by using ``python -m <command line tool>`` (if supported by the tool) or
      ``{env_bin_dir}/<command line tool>``. If you forget to do that you will get an error.

.. conf::
    :keys: always_copy, alwayscopy
    :default: False
    :version_added: 2.6

    Force virtualenv to always copy rather than symlink. Note the default value may be overwritten by the
    ``VIRTUALENV_COPIES`` or ``VIRTUALENV_ALWAYS_COPY`` (in that order) environment variables.  This is useful for
    situations where hardlinks don't work (e.g. running in VMS with Windows guests).
    Changing this setting recreates the environment so virtualenv can apply the new copy policy.

.. conf::
    :keys: download
    :version_added: 3.10
    :default: False

    True if you want virtualenv to upgrade pip/wheel/setuptools to the latest version. Note the default value may be
    overwritten by the ``VIRTUALENV_DOWNLOAD`` environment variable. If (and only if) you want to choose a specific
    version (not necessarily the latest) then you can add ``VIRTUALENV_PIP=20.3.3`` (and similar) to your :ref:`set_env`.
    Changing this setting recreates the environment because virtualenv downloads packages during creation.

.. conf::
    :keys: virtualenv_spec
    :default: ""
    :version_added: 4.42
    :version_changed: 4.56

    A :pep:`440` version specifier for virtualenv (e.g. ``virtualenv<20.22.0``). When set, tox bootstraps the specified
    virtualenv version into an isolated environment and drives it via subprocess, instead of using the imported
    virtualenv library. This enables environments targeting Python versions that are incompatible with the virtualenv
    installed alongside tox. tox prepares the bootstrap when it creates the target environment. You can inspect the
    configuration with ``tox config`` or list environments with ``tox list`` while offline.

    Explicit values must name ``virtualenv`` with optional version specifiers. pip options, direct references, extras,
    environment markers, arbitrary equality (``===``), and versions pip reads as an archive file name (such as
    ``virtualenv==20.21.0+x.zip``) are rejected before the bootstrap environment is created.

    Left empty (the default), tox derives the value automatically: it inspects the environment's :ref:`base_python` and,
    only when the installed virtualenv can no longer *create* that interpreter, pins the newest virtualenv that still
    can. The pin is applied for that environment alone, so environments targeting supported Pythons keep using the
    imported virtualenv with zero overhead. tox downgrades only when every ``base_python`` candidate is unsupported by
    the installed virtualenv -- if any candidate would resolve to a creatable interpreter, no pin is applied. Set the
    value explicitly to override this choice.

    The bootstrap environment is cached in ``.virtualenv-bootstrap/`` under :ref:`work_dir` (keyed by a hash of the spec
    string). tox rebuilds the cache if the installed version no longer matches or the virtualenv module is missing.
    Concurrent access is protected by a file lock. The cache parent must resolve inside
    :ref:`work_dir`; tox rejects a symlink or Windows junction pointing outside it before opening the lock.
    tox rebuilds an entry that resolves outside the cache before checking its virtualenv version.
    On Windows, tox builds the environment under the work directory before moving it into the cache. A junction at the
    cache entry cannot redirect creation writes. The work directory must allow creating temporary subdirectories. A
    linked project work directory remains supported.

    .. tab:: TOML

        .. code-block:: toml

            [env.legacy]
            base_python = ["python3.6"]
            virtualenv_spec = "virtualenv<20.22.0"
            commands = [["python", "-c", "import sys; print(sys.version)"]]

            [env.modern]
            base_python = ["python3.15"]
            commands = [["python", "-c", "import sys; print(sys.version)"]]

    .. tab:: INI (deprecated)

        .. code-block:: ini

            [testenv:legacy]
            base_python = python3.6
            virtualenv_spec = virtualenv<20.22.0
            commands = python -c 'import sys; print(sys.version)'

            [testenv:modern]
            base_python = python3.15
            commands = python -c 'import sys; print(sys.version)'

    Changing this value triggers automatic environment recreation (the spec is included in the cache key).

    See :ref:`virtualenv-version-pinning` for background on when and why to use this setting.

Python virtual environment packaging
====================================

.. conf::
    :keys: meta_dir
    :version_added: 4.0.0
    :default: {env_dir}/.meta

    Directory where to put the project metadata files. tox creates missing parent directories. A file at this path or
    at a parent directory prevents the build.

    tox refuses a symlink or Windows junction at this path, or at a directory leading to it as for :ref:`env_dir`,
    because the build frontend empties the directory before preparing metadata.

.. conf::
    :keys: pkg_dir
    :version_added: 4.0.0
    :default: {env_dir}/dist

    Directory where to put project packages. This is a setting of the packaging environments (``.pkg`` by default), so
    run environments do not set it and ``{pkg_dir}`` in a run environment does not resolve to the package directory.
    To use it there, refer to the packaging environment, for example to upload the built packages:

    .. tab:: TOML

       .. code-block:: toml

          [env.publish]
          commands = [["twine", "upload", { replace = "glob", pattern = "{[env:.pkg]pkg_dir}/*", extend = true }]]

    .. tab:: INI (deprecated)

       .. code-block:: ini

          [testenv:.pkg]
          pkg_dir = {tox_root}/dist

          [testenv:publish]
          commands = twine upload {glob:{[testenv:.pkg]pkg_dir}/*}

    In TOML the reference resolves only when some environment in the configuration builds a package through ``.pkg``;
    otherwise it stays as literal text. In INI the referenced section must set the value itself, as
    ``[testenv:.pkg]`` does here. A separate :ref:`wheel_build_env` may build the wheel into a different directory; to
    share one directory between the packaging environments, set ``pkg_dir`` in ``env_pkg_base`` (TOML) or ``[pkgenv]``
    (INI), and in INI refer to it as ``{[pkgenv]pkg_dir}``. See :ref:`glob substitution` for the pattern syntax.

    tox refuses a symlink or Windows junction at this path or between it and :ref:`work_dir` (:ref:`tox_root` for a path
    outside the work directory), since the build backend would replace a same-named file in the link target. A link at
    or above the work directory, or on a path outside :ref:`tox_root`, is still followed.

For INI ``config_settings_*`` entries, tox reads one ``key=value`` pair per line. A substitution inside one pair cannot
add another line; a substitution occupying a whole line can supply several pairs.

.. conf::
    :keys: config_settings_get_requires_for_build_sdist
    :version_added: 4.11

    Config settings (``dict[str, str]``) passed to the ``get_requires_for_build_sdist`` backend API endpoint.

.. conf::
    :keys: config_settings_build_sdist
    :version_added: 4.11

    Config settings (``dict[str, str]``) passed to the ``build_sdist`` backend API endpoint.

.. conf::
    :keys: config_settings_get_requires_for_build_wheel
    :version_added: 4.11

    Config settings (``dict[str, str]``) passed to the ``get_requires_for_build_wheel`` backend API endpoint.

.. conf::
    :keys: config_settings_prepare_metadata_for_build_wheel
    :version_added: 4.11

    Config settings (``dict[str, str]``) passed to the ``prepare_metadata_for_build_wheel`` backend API endpoint.

.. conf::
    :keys: config_settings_build_wheel
    :version_added: 4.11

    Config settings (``dict[str, str]``) passed to the ``build_wheel`` backend API endpoint.

.. conf::
    :keys: config_settings_get_requires_for_build_editable
    :version_added: 4.11

    Config settings (``dict[str, str]``) passed to the ``get_requires_for_build_editable`` backend API endpoint.

.. conf::
    :keys: config_settings_prepare_metadata_for_build_editable
    :version_added: 4.11

    Config settings (``dict[str, str]``) passed to the ``prepare_metadata_for_build_editable`` backend API endpoint.

.. conf::
    :keys: config_settings_build_editable
    :version_added: 4.11

    Config settings (``dict[str, str]``) passed to the ``build_editable`` backend API endpoint.

.. conf::
    :keys: fresh_subprocess
    :version_added: 4.14.0
    :default: True if build backend is setuptools otherwise False

    A flag controlling if each call to the build backend should be done in a fresh subprocess or not (especially older
    build backends such as ``setuptools`` might require this to discover newly provisioned dependencies).

Pip installer
=============

.. conf::
    :keys: install_command
    :default: python -I -m pip install {opts} {packages}
    :version_added: 1.6

    Determines the command used for installing packages into the virtual environment; both the package under test and its
    dependencies (defined with :ref:`deps`). Must contain the substitution key ``{packages}`` which will be replaced by
    the package(s) to install.  You should also accept ``{opts}`` -- it will contain index server options such as
    ``--pre`` (configured as ``pip_pre``).

    In TOML, write ``{opts}`` and ``{packages}`` as separate list entries. They also work in lists included with
    ``replace = "ref"`` or selected with ``replace = "if"``. Tox passes matching text from an environment
    variable as a literal argument.

    .. note::

       You can also provide arbitrary commands to the ``install_command``. Please take care that these commands can be
       executed on the supported operating systems. When executing shell scripts we recommend to not specify the script
       directly but instead pass it to the appropriate shell as argument (e.g. prefer ``bash script.sh`` over
       ``script.sh``).

.. conf::
    :keys: list_dependencies_command
    :default: pip freeze --all (with isolated Python imports)
    :version_added: 2.4

    The ``list_dependencies_command`` setting is used for listing the packages installed into the virtual environment.
    This command will be executed only if executing on Continuous Integrations is detected (for example set environment
    variable ``CI=1``) or if journal is active. In TOML configurations, reference this Command value using
    ``{replace = "ref"}`` with ``extend = true`` rather than string interpolation.

.. conf::
    :keys: pip_pre
    :default: false
    :version_added: 1.9

    If ``true``, adds ``--pre`` to the ``opts`` passed to :ref:`install_command`. This will cause it to install the
    latest available pre-release of any dependencies without a specified version. If ``false``, pip will only install
    final releases of unpinned dependencies. Turning this setting on or off recreates the environment so pip can
    select versions again.

.. conf::
    :keys: constrain_package_deps
    :default: false
    :version_added: 4.4.0

    If ``constrain_package_deps`` is true, then tox will create and use ``{env_dir}{/}constraints.txt`` when installing
    package dependencies during ``install_package_deps`` stage. When this value is set to false, any conflicting package
    dependencies will override explicit dependencies and constraints passed to :ref:`deps`.

    Each constraint must fit on one line of that file. tox fails the environment when a constraint would contain a
    line break, end in a backslash or start with a pip option.

    This option has no effect when :ref:`constraints` is set, as the constraints option already applies to package
    dependency installation.

    tox writes final text into the generated constraints file, which pip would `expand
    <https://pip.pypa.io/en/stable/reference/requirements-file-format/#using-environment-variables>`_ again, so tox
    fails the run when the file holds ``${NAME}`` and ``NAME`` is set.

.. conf::
    :keys: use_frozen_constraints
    :default: false
    :version_added: 4.4.0

    When ``use_frozen_constraints`` is true, tox uses :ref:`list_dependencies_command` to write installed versions to
    ``{env_dir}{/}constraints.txt``. tox skips editable installs listed with ``-e`` because pip refuses them as constraints.

    When false, tox uses the specifications in :ref:`deps` and any requirements or constraints files they reference.
    It strips extras and omits editables, local directories and source archives.

    This setting has no effect when :ref:`constrain_package_deps` is false or :ref:`constraints` is set.

********************
 User configuration
********************

tox allows creation of user level config-file to modify default values of the CLI commands. It is located in the
OS-specific user config directory under ``tox/config.ini`` path, see ``tox --help`` output for exact location. It can be
changed via ``TOX_USER_CONFIG_FILE`` environment variable. Example configuration:

.. code-block:: ini

    [tox]
    skip_missing_interpreters = true

*****************************************
 Set CLI flags via environment variables
*****************************************

Set a CLI option's default with ``TOX_<option>``. For example, ``TOX_WORK_DIR`` sets the default for ``--workdir``; an
explicit ``--workdir`` flag takes precedence. When ``TOX_ENV_NAME`` is set, tox ignores ``TOX_WORK_DIR`` so a nested run
uses its own work directory. Use ``--workdir`` to share one. ``TOX_OVERRIDE`` sets the ``--override`` option. For
options accepting more than one argument, use ``;`` to separate the values.

An explicit ``-e``, ``-m`` or ``-f`` takes precedence over ``TOX_LABELS`` and ``TOX_FACTORS`` and over ``labels`` and
``factors`` in the user configuration file. For example, ``TOX_LABELS=check tox -e docs`` runs only ``docs`` and
``TOX_FACTORS=py313 tox -f lint`` runs only the environments with the ``lint`` factor.

Relative ``TOX_INSTALL_PKG`` and user configuration ``install_pkg`` defaults are resolved from the invocation directory,
like an explicit ``--installpkg`` path.

All configuration inside the configuration file may be overwritten via the ``TOX_OVERRIDE``, note in this case the
configuration file and its access (section/table + key) are needed. Here we demonstrate with a ``tox.ini`` file:

.. code-block:: bash

    # set FOO and bar as passed environment variable
    $ env 'TOX_OVERRIDE=testenv.pass_env=FOO,BAR' tox c -k pass_env -e py
    [testenv:py]
    pass_env =
      BAR
      FOO
      <default pass_envs>

.. code-block:: bash

    # append FOO and bar as passed environment variable to the list already defined in
    # the tox configuration
    $ env 'TOX_OVERRIDE=testenv.pass_env+=FOO,BAR' tox c -k pass_env -e py
    [testenv:py]
    pass_env =
      BAR
      FOO
      <pass_envs defined in configuration>
      <default pass_envs>

Separate overrides with a semicolon. A space after the semicolon is optional.

.. code-block:: bash

    $ env 'TOX_OVERRIDE=testenv.deps=httpx; testenv.base_python=3.12' .tox/dev/bin/tox c \
          -k deps base_python -e py
    [testenv:py]
    deps = httpx
    base_python = 3.12

************************************************
 Overriding configuration from the command line
************************************************

The section name in a command-line override depends on the configuration format. Use ``env_run_base`` or ``env.<name>``
in ``tox.toml``. For native ``pyproject.toml`` configuration, include the ``tool.tox.`` prefix, as in ``-x
tool.tox.env_run_base.deps+=pytest-xdist``. Without the prefix, tox silently ignores this override. For INI
configuration, use ``testenv`` or ``testenv:<name>``.

Both ``-x`` and ``TOX_OVERRIDE`` ignore whitespace around the whole key, including before ``=`` or ``+=``. For example,
``-x 'testenv.deps +=pytest'`` appends ``pytest``. Spaces inside an environment name remain significant.

The following examples use this configuration:

.. tab:: TOML

    .. code-block:: toml

        # tox.toml
       [env_run_base]
       deps = ["pytest"]
       set_env = { foo = "bar" }
       commands = [[ "pytest", "tests" ]]

.. tab:: INI (deprecated)

    .. code-block:: ini

     [testenv]
     deps = pytest
     set_env =
       foo=bar
     commands = pytest tests

You could enable ``ignore_errors`` by running:

.. tab:: TOML

    .. code-block:: bash

       tox --override env_run_base.ignore_errors=True

.. tab:: INI (deprecated)

    .. code-block:: bash

       tox --override testenv.ignore_errors=True

You could add additional dependencies by running:

.. tab:: TOML

    .. code-block:: bash

       tox --override env_run_base.deps+=pytest-xdist

.. tab:: INI (deprecated)

    .. code-block:: bash

       tox --override testenv.deps+=pytest-xdist

An append override aimed at one environment, such as ``env.py.deps+=pytest-xdist`` or ``testenv:py.deps+=pytest-xdist``,
adds to the value that environment inherits from ``env_run_base`` or ``[testenv]`` when it does not set the key itself.

``+=`` extends a list (such as ``deps``, ``constraints``, ``commands``, :ref:`env_list` or ``depends``), a set (such as
``labels``), a dictionary or :ref:`set_env`. Appending to a single value, such as ``description``, fails.

You could set additional environment variables by running:

.. tab:: TOML

    .. code-block:: bash

       tox --override env_run_base.set_env+=baz=quux

.. tab:: INI (deprecated)

    .. code-block:: bash

       tox --override testenv.set_env+=baz=quux

For :ref:`set_env`, an appended override replaces matching keys from the configuration or an earlier override. Within
one override, direct assignments take precedence over included blocks. Direct assignments in a later override also take
precedence over blocks from an earlier override. Values resolve after merging, so references to other ``set_env`` keys
read their final values. These rules also apply when another section references the overridden ``set_env``.

TOML references retain the shape of their source: include a table as one entry, and use ``extend = true`` when including
an array of tables inside another array. A reference used as the whole ``set_env`` value accepts a table, an array, or a
string. Env-file paths resolve in the consuming environment, after its direct assignments and overrides have registered
their keys.

You can specify overrides multiple times on the command line to append multiple items:

.. tab:: TOML

    .. code-block:: bash

       tox -x env_run_base.set_env+=foo=bar -x env_run_base.set_env+=baz=quux
       tox -x env_run_base.deps+=pytest-xdist -x env_run_base.deps+=pytest-cov

.. tab:: INI (deprecated)

    .. code-block:: bash

       tox -x testenv.set_env+=foo=bar -x testenv.set_env+=baz=quux
       tox -x testenv.deps+=pytest-xdist -x testenv.deps+=pytest-cov

Or reset override and append to that (note the first override is ``=`` and not ``+=``):

.. tab:: TOML

    .. code-block:: bash

       tox -x env_run_base.deps=pytest-xdist -x env_run_base.deps+=pytest-cov

.. tab:: INI (deprecated)

    .. code-block:: bash

       tox -x testenv.deps=pytest-xdist -x testenv.deps+=pytest-cov

Substitutions inside an override
================================

.. versionadded:: 4.61

An override value goes through the same substitution pass as a value written in the configuration file, so
``{posargs}``, ``{env:VAR}``, ``{env_name}`` and the rest resolve there too:

.. code-block:: bash

    $ tox -x env_run_base.commands='pytest {posargs:tests}' -e py -- -k slow

This runs ``pytest -k slow``. An override is a command line string whatever the configuration file format, so the ini
spelling of a substitution applies in a TOML project as well.

Overrides propagate through references
======================================

.. versionadded:: 4.56

An override targeting a base value is applied before that value is referenced elsewhere, so overriding shared
configuration once updates every environment that references it. Given a base ``extras`` that the ``test`` environment
extends:

.. tab:: TOML

    .. code-block:: toml

       [tool.tox.env_run_base]
       extras = [ "red" ]

       [tool.tox.env.test]
       extras = [
         { replace = "ref", of = [ "tool", "tox", "env_run_base", "extras" ], extend = true },
         "green",
       ]

    Overriding the base propagates into ``test`` (``test`` resolves to ``blue, green``):

    .. code-block:: bash

       tox c -e test -k extras -x tool.tox.env_run_base.extras=blue

.. tab:: INI (deprecated)

    .. code-block:: ini

       [testenv]
       extras = red

       [testenv:test]
       extras = {[testenv]extras} green

    Overriding the base propagates into ``test`` (``test`` resolves to ``blue green``):

    .. code-block:: bash

       tox c -e test -k extras -x testenv.extras=blue

    The referencing environment also reads override text as written: comment stripping, ``\#`` unescaping and factor
    filtering apply to the file only. A ``#`` needs no escape and a written ``\#`` stays, so ``-x 'testenv.deps=pkg @
    https://host/pkg.whl#sha256=...'`` keeps its hash pin in ``test`` too.

Escaping dots in override keys
==============================

.. versionadded:: 4.52

Environment names can contain literal dots (e.g., ``py3.14``). Since ``.`` is also the separator between namespace
components and the config key, you need to escape literal dots with a backslash (``\.``) so they are not treated as
separators:

.. tab:: TOML

    .. code-block:: bash

       tox -x 'env.3\.14.deps=pytest-xdist'

.. tab:: INI (deprecated)

    .. code-block:: bash

       tox -x 'testenv:3\.14.deps=pytest-xdist'

Multiple dots can be escaped in the same key: ``-x 'some\.dotted\.name.key=val'``. A backslash not followed by a dot
passes through literally.

.. _factors:

*********
 Factors
*********

An environment name is a list of factors joined by ``-``. ``py313-django50-cov`` has the factors ``py313``, ``django50``
and ``cov``. One environment section then covers a whole matrix. Combinations of factors decide which environments
exist, and each setting picks a value per factor.

Naming
======

Each selected environment name must be one path component. tox rejects ``.`` and ``..``, absolute paths, and names
containing the platform's path separators before creating an environment. An empty name in ``env_list`` is also
rejected.

tox accepts letters, digits, underscores and dots in a factor, so ``3.14`` and ``django_5`` are both valid. ``-``
separates factors and ``,`` separates environment names, so a factor contains neither:

.. code-block:: ini

    [tox]
    env_list = 3.14-django50, 3.14-django42, lint

Environment names can also contain characters such as ``+``. Use ``[testenv:c++]`` in INI or ``[env."c++"]`` in TOML. In
``c++-debug``, the ``debug:`` condition still applies. INI treats ``c++:`` as plain text.

tox compares factors as plain text, so ``*`` and ``?`` in a name match nothing.

Implicit factors
================

tox adds two factors to every condition that no environment name contains:

- the platform, which :data:`sys.platform` reports as ``linux``, ``darwin`` or ``win32``
- the machine architecture, such as ``arm64`` or ``x86_64``, unless the environment name already carries one

.. code-block:: ini

    [testenv]
    deps =
        pytest
        linux: pytest-xvfb

Neither is part of an environment name, so neither can select an environment. ``tox run -f darwin`` matches nothing.

Where factors apply
===================

A condition applies a setting only in environments containing a factor. INI writes it as a prefix, TOML as a ``replace =
"if"`` table; :ref:`conditional-settings` and :ref:`conditional-value-reference` cover the syntax of each.

Generation creates environments from factor combinations. INI expands braces in ``env_list`` and in section names, TOML
composes structured dicts; :ref:`generative-environment-list` covers both.

Selecting environments by factor
================================

``-f`` runs the environments whose name contains the factors you give. Given ``env_list = 3.14-django50, 3.14-django42,
lint``:

.. code-block:: console

    $ tox run -f django50          # 3.14-django50
    $ tox run -f 3.14 django50     # 3.14-django50, since both factors must be present
    $ tox run -f django50 -f lint  # 3.14-django50 and lint, since either group will do

Several factors after one ``-f`` require all of them; repeating ``-f`` accepts any of the groups. Use ``-e`` to name
environments outright instead.

tox refuses a factor that appears in no environment name and suggests the closest one: ``tox run -f djano50`` fails with
``did you mean django50?``.

Pitfalls
========

A condition needs whitespace after its colon. ``django50: pytest`` is a condition. ``django50:pytest`` is an ordinary
value holding a colon, and tox installs a dependency by that name.

In INI, tox also treats a factor named in a condition as an environment name. A ``[testenv]`` with ``docs: sphinx``
answers to ``tox run -e docs`` even when ``docs`` appears in no ``env_list``.

***********
 TOML only
***********

These additional rules are active for native TOML configuration files.

String elements (excluding keys) will be transformed according to the :ref:`Substitutions <substitution>` section. If a
substitution fails, tox names the setting and the cause. For example, ``{glob:}`` in ``env.py.commands`` reports
``failed to load py.commands: No pattern was supplied in glob substitution``.

.. _toml-string-references:

String substitution references
==============================

.. versionadded:: 4.21

The environment below reads its description from another TOML table with a ``{[table]key}`` reference.

.. code-block:: toml

    [envvars]
    label = "Unit tests"

    [env.unit]
    description = "{[envvars]label}"

In ``pyproject.toml``, use the full table path, such as ``{[tool.tox.envvars]label}`` for ``[tool.tox.envvars]``.

A reference to ``[env.<name>]`` in ``tox.toml`` or ``[tool.tox.env.<name>]`` in ``pyproject.toml`` uses the referenced
environment's configuration and substitutions. For an ordinary table such as ``[envvars]``, tox reads the key directly
and resolves substitutions in the environment that uses the reference.

An ``env_base`` template reference reads keys defined in the template. Reference a generated environment to read an
inherited value or to reach a template whose name contains a literal dot.

Configuration reference
=======================

.. versionadded:: 4.21

You can reference other configurations via the ``ref`` replacement. This can either be of type:

- ``env``, in this case the configuration is loaded from another tox environment, where string substitution will happen
  in that environments scope:

      .. code-block:: toml

          [env.src]
          extras = ["A", "{env_name}"]
          [env.dest]
          extras = [{ replace = "ref", env = "src", key = "extras", extend = true }, "B"]

  In this case ``dest`` environments ``extras`` will be ``A``, ``src``, ``B``.

  Inside ``set_env`` the table resolves like the ``{[env.src]key}`` string it stands for: the variable gets the value
  ``src`` resolved, and tox does not substitute it a second time. A list setting such as ``deps`` gives its entries
  joined by line breaks.

- ``raw``, in this case the configuration is loaded as raw, and substitution executed in the current environments scope:

      .. code-block:: toml

          [env.src]
          extras = ["A", "{env_name}"]
          [env.dest]
          extras = [{ replace = "ref", of = ["env", "src", "extras"], extend = true }, "B"]

  In this case ``dest`` environments ``extras`` will be ``A``, ``dest``, ``B``.

The ``extend`` flag controls if after replacement the value should be replaced as is in the host structure (when flag is
false -- by default) or be extended into. This flag only operates when the host is a list. A list (or set) result is
spread into the host, while a scalar string result is appended as a single element -- so a scalar ``then``/``else``
(e.g. ``then = "-v"``) adds one item rather than its individual characters, and a false ``if`` with no ``else`` adds
nothing.

An extending ``replace`` table cannot also set a nonempty ``marker``. Markers on ``set_env`` values remain supported.

When referencing Command-type configuration values (like ``list_dependencies_command``), the reference automatically
extracts the command's argument list, making it compatible with TOML's structured ``commands`` format. For example:

    .. code-block:: toml

        [tool.tox.env.a]
        package = "skip"
        commands = [[{ replace = "ref", env = "a", key = "list_dependencies_command", extend = true }]]

This expands the Command's args into the command list, avoiding the need for string interpolation which doesn't work
properly with Command values in TOML.

Positional argument reference
=============================

.. versionadded:: 4.21

You can reference positional arguments via the ``posargs`` replacement:

.. code-block:: toml

    [env.A]
    commands = [["python", { replace = "posargs", default = ["a", "b"], extend = true } ]]

If the positional arguments are not set commands will become ``python a b``, otherwise will be ``python posarg-set``.
The ``extend`` option instructs tox to unroll the positional arguments within the host structure. Without it the result
would become ``["python", ["a", "b"]`` which would be invalid.

Positional arguments are passed through literally by default. Set ``substitute = true`` to expand tox substitutions
within each argument, such as ``{env_name}`` for per-environment report paths:

.. code-block:: toml

    [env_run_base]
    commands = [["pytest", { replace = "posargs", extend = true, substitute = true }]]

For example, ``tox -e py -- --junitxml=reports/{env_name}.xml`` passes ``--junitxml=reports/py.xml`` to pytest. Each
positional argument remains a separate argument, even if its substituted value contains spaces. Substitutions in
``default`` values are expanded regardless of this option.

Note that:

.. code-block:: toml

    [env.A]
    commands = [["python", "{posargs}" ]]

Differs in sense that the positional arguments will be set as a single argument, while in the original example they are
passed through as separate.

Empty commands groups will be ignored:

.. code-block:: toml

    [env.A]
    commands = [[], ["pytest"]]

will only invoke pytest. This is especially useful together with posargs allowing you to opt out of running a set of
commands:

    .. code-block:: toml

        [env.A]
        commands = [
            { replace = "posargs", default = ["python", "patch.py"]},
            ["pytest"]
        ]

When running ``tox run -e A`` it will invoke ``python patch.py`` followed by pytest. When running ``tox run -e A --`` it
will invoke only pytest.

Environment variable reference
==============================

.. versionadded:: 4.21

You can reference environment variables via the ``env`` replacement:

.. code-block:: toml

    [env.A]
    set_env.COVERAGE_FILE = { replace = "env", name = "COVERAGE_FILE", default = "ok" }

If the environment variable is set then the ``COVERAGE_FILE`` will become that, otherwise will default to ``ok``.

Inside ``set_env`` the table resolves like ``{env:NAME:DEFAULT}``: it reads another ``set_env`` key named ``NAME``
first, see :ref:`set_env resolution rules <set-env-resolution>`. Naming its own key, as above, reads the host variable.

References within set_env
=========================

.. versionadded:: 4.21.1

When you want to inherit ``set_env`` from another environment you can use the feature that if you pass a list of
dictionaries to ``set_env`` they will be merged together, for example:

.. code-block:: toml

    [tool.tox.env_run_base]
    set_env = { A = "1", B = "2"}

    [tool.tox.env.magic]
    set_env = [
        { replace = "ref", of = ["tool", "tox", "env_run_base", "set_env"]},
        { C = "3", D = "4"},
    ]

Here the ``magic`` tox environment will have both ``A``, ``B``, ``C`` and ``D`` environments set.

When two entries set the same key, the later entry wins. A ``ref`` that leads back to itself fails with ``circular
reference`` and the chain of ``of`` paths.

Glob pattern reference
======================

.. versionadded:: 4.40

You can expand file system glob patterns via the ``glob`` replacement. Matched paths are sorted for deterministic
output, and relative patterns are resolved against ``tox_root``. The ``**`` wildcard matches any number of directories
recursively.

.. code-block:: toml

    [env.A]
    commands = [["twine", "upload", { replace = "glob", pattern = "dist/*.whl", extend = true }]]

When used with ``extend = true`` the matched files are expanded as separate arguments in the host list. Without
``extend`` the matches are joined as a single space-separated string.

If no files match and a ``default`` is provided it will be used as fallback:

.. code-block:: toml

    [env.A]
    commands = [["twine", "upload", { replace = "glob", pattern = "dist/*.whl", default = ["fallback.whl"], extend = true }]]

When no files match and no default is given, the result is an empty string (or empty list with ``extend``).

``pattern`` and ``default`` take substitutions and nested ``replace`` tables, as in ``pattern = "{env_name}/*.whl"``.
Inside ``set_env`` the table resolves like ``{glob:PATTERN:DEFAULT}`` when the value is read, so ``{env:NAME}`` sees the
other ``set_env`` keys.

.. _conditional-value-reference:

Conditional value reference
===========================

.. versionadded:: 4.40

    Conditional value replacement with ``env.VAR`` lookups.

.. versionchanged:: 4.42

    Added ``factor.NAME`` lookups for environment name factors and platform.

.. versionchanged:: 4.50

    Added ``factor['NAME']`` and ``env['VAR']`` subscript syntax and ``env_name`` variable.

You can conditionally select values based on environment variables and factors via the ``if`` replacement. The
``condition`` field accepts an expression language that supports ``env.VAR_NAME`` lookups for environment variables,
``factor.NAME`` lookups for environment name factors and platform, ``==``/``!=`` comparisons, and ``and``/``or``/``not``
boolean logic.

**Check if an environment variable is set (non-empty):**

.. code-block:: toml

    [env.A]
    set_env.MATURITY = { replace = "if", condition = "env.TAG_NAME", then = "production", "else" = "testing" }

If ``TAG_NAME`` is set and non-empty, ``MATURITY`` becomes ``production``, otherwise ``testing``.

**Compare an environment variable to a value:**

.. code-block:: toml

    [env.A]
    set_env.MODE = { replace = "if", condition = "env.CI == 'true'", then = "ci", "else" = "local" }

**Combine conditions with boolean logic:**

.. code-block:: toml

    [env.A]
    set_env.DEPLOY_TARGET = { replace = "if", condition = "env.CI and env.DEPLOY", then = "production", "else" = "none" }

    [env.B]
    pass_env = [{ replace = "if", condition = "env.CI or env.LOCAL", then = ["AWS_*"], "else" = [], extend = true }]

    [env.C]
    commands = [["pytest", { replace = "if", condition = "not env.CI", then = ["--pdb"], "else" = [], extend = true }]]

    [env.D]
    set_env.LOG_LEVEL = { replace = "if", condition = "env.MODE != 'prod'", then = "DEBUG", "else" = "INFO" }

**Omitting the else clause** defaults to an empty string:

.. code-block:: toml

    [env.A]
    set_env.DEPLOY_FLAG = { replace = "if", condition = "env.DEPLOY", then = "1" }

**Nested substitutions** in ``then``/``else`` values are processed normally:

.. code-block:: toml

    [env.A]
    set_env.TEST_ENV = { replace = "if", condition = "env.DEPLOY", then = "{env_name}", "else" = "local" }

**With extend in list contexts:**

.. code-block:: toml

    [env.A]
    commands = [["pytest", { replace = "if", condition = "env.VERBOSE", then = ["--verbose", "--debug"], "else" = ["--quiet"], extend = true }]]

**Check if a factor is present:**

.. code-block:: toml

    [env_run_base]
    deps = [
        "pytest",
        { replace = "if", condition = "factor.django50", then = ["Django>=5.0,<5.1"], extend = true },
    ]

If the environment name contains ``django50`` (e.g., ``py313-django50``), the Django dependency is added.

**Check for platform factors:**

.. code-block:: toml

    [env_run_base]
    commands = [
        { replace = "if", condition = "factor.linux", then = [["pytest", "--numprocesses=auto"]], extend = true },
        { replace = "if", condition = "not factor.linux", then = [["pytest"]], extend = true },
    ]

The current platform (``sys.platform`` value like ``linux``, ``darwin``, ``win32``) is automatically available as a
factor without requiring it in the environment name.

**Combine factor conditions with environment variables:**

.. code-block:: toml

    [env_run_base]
    commands = [["pytest", { replace = "if", condition = "factor.linux and env.CI", then = ["--numprocesses=auto"], "else" = [], extend = true }]]

**Check factors with non-identifier names:**

Factor names like ``3.14`` are not valid Python identifiers, so ``factor.3.14`` would be a syntax error. Use subscript
syntax instead:

.. code-block:: toml

    [env."test-3.14"]
    commands = [
        ["pytest", { replace = "if", condition = "factor['3.14']", then = ["--strict-markers"], "else" = [], extend = true }],
    ]

In this example, the environment name ``test-3.14`` has factors ``test`` and ``3.14``. The subscript syntax also works
for environment variables: ``env['CI']`` is equivalent to ``env.CI``.

**Check the environment name:**

Use ``env_name`` to match the full environment name as a string:

.. code-block:: toml

    [env_run_base]
    set_env.CUSTOM_FLAG = { replace = "if", condition = "env_name == 'test-3.14'", then = "enabled", "else" = "" }

**Condition expression reference:**

- ``env.VAR`` -- value of environment variable ``VAR`` (empty string if unset); truthy when non-empty
- ``env['VAR']`` -- same as ``env.VAR``
- ``factor.NAME`` -- ``True`` if ``NAME`` is a factor in the environment name or platform; ``False`` otherwise
- ``factor['NAME']`` -- same as ``factor.NAME``, for names that aren't valid Python identifiers (e.g. ``3.14``)
- ``env_name`` -- the full environment name as a string
- ``==``, ``!=`` -- string comparison
- ``and``, ``or``, ``not`` -- boolean logic
- ``'string'`` -- string literal

**********
 INI only
**********

These additional rules are active for native INI configuration.

The value for each setting in an INI configuration will be transformed according to the :ref:`Substitutions
<substitution>` section.

Substitution for values from other sections
===========================================

.. versionadded:: 1.4

Use ``{[sectionname]valuename}`` to share a value across INI sections. Section names can contain colons and dots. For
example, ``{[tool:pytest]addopts}`` reads ``addopts`` from ``[tool:pytest]``. Use ``{[tool:pytest]addopts:-ra}`` to
supply ``-ra`` if the section or option is missing.

A ``[tox]`` reference finds a core setting under any of its names. A ``[testenv]``, ``[testenv:NAME]`` or ``[pkgenv]``
reference made from an environment finds a setting under any name the type of that environment defines for it, so
``{[testenv]setenv}`` reads a ``set_env`` setting and ``{[testenv]basepython}`` reads ``base_python``. A name the
environment's type does not define matches as written: ``{[testenv]setupdir}`` from a run environment does not read
``package_root``, which only packaging environments define. References outside an environment, such as one in
``env_list`` or ``labels``, and references to other sections match the key as written. Settings that tox reads while it
is still setting up an environment, such as ``runner``, ``base``, ``skip_install`` and ``use_develop``, match a
reference key as written, since the environment does not define the other names yet.

When the named section sets the setting under any of its names, the reference reads that text and resolves it in the
environment holding the reference. With ``[testenv:build]`` setting ``envdir = {toxworkdir}/{env_name}-venv``, ``env_dir
= {[testenv:build]env_dir}`` in ``[testenv:test]`` gives ``.tox/test-venv``, as ``{[testenv:build]envdir}`` does.

Define shared dependencies once and include them in each environment that needs them.

.. code-block:: ini

    [base]
    deps =
        pytest
        mock
        pytest-xdist

    [testenv:dulwich]
    deps =
        dulwich
        {[base]deps}

    [testenv:mercurial]
    deps =
        mercurial
        {[base]deps}

tox substitutes the referenced value again in the environment that refers to it. Inside :ref:`set_env`, tox pastes the
referenced lines as if you wrote them in place and substitutes each value when it reads it, see :ref:`set_env resolution
rules <set-env-resolution>`.

In :ref:`commands`, :ref:`commands_pre` and :ref:`commands_post` a reference alone on its line expands to one command
per referenced line. A substitution later on that line, as in ``{[testenv:lint]commands} {posargs}``, adds its value to
the last of those commands. A reference with text right after it, or with text or another substitution before it on its
line, as in ``{env:WRAPPER} {[testenv:lint]commands}``, joins the referenced lines into that command as arguments:

.. code-block:: ini

    [testenv:lint]
    deps =
        ruff
        mypy
    commands =
        ruff check .
        mypy src

    [testenv:ci]
    commands =
        pip install {[testenv:lint]deps}
        {[testenv:lint]commands}

Here ``ci`` runs ``pip install ruff mypy``, then ``ruff check .`` and ``mypy src``.

Every other list or set setting, such as :ref:`requires`, :ref:`base_python`, :ref:`pass_env`,
:ref:`allowlist_externals` or :ref:`extras`, holds one entry per line or, when it has a single line, entries separated
by commas. When the value stays on one line after substitution, commas inside a wildcard character class stay in the
pattern, so ``pass_env = FOO_[A,B], BAR`` has two patterns. Commas can also separate extras or version constraints
within a requirement. For example, ``requires = requests[security,socks], myplugin>=1,<2`` has two requirements. If a
substitution can expand to multiple lines, write each requirement or pattern on its own line.

A substitution that is an entry by itself, as in ``make, {env:MORE_TOOLS}``, expands to as many entries as its value
holds. One that shares its entry with other text, as in ``tox-uv=={env:TOX_UV_VERSION}``, supplies a part of that one
entry, so tox fails when its value contains a line break or, when commas separate the entries, a comma. Text overrides
supplied with ``-x`` or ``TOX_OVERRIDE`` follow the same rule.

.. _conditional-settings:

Conditional settings
====================

- Configurations may be set conditionally within the ``tox.ini`` file. If a line starts with an environment name or
  names, separated by a comma, followed by ``:`` the configuration will only be used if the environment name(s) matches
  the executed tox environment. For example:

  .. code-block:: ini

      [testenv]
      deps =
         pip
         format: black
         py310,py39: pytest

  Here pip will be always installed as the configuration value is not conditional. black is only used for the ``format``
  environment, while ``pytest`` is only installed for the ``3.10`` and ``3.9`` environments.

- **Negative factors**: prefixing a factor name with ``!`` inverts the match -- the line is included only when the
  factor is *not* present in the environment name:

  .. code-block:: ini

      [testenv]
      deps =
          !lint: pytest
          !lint: coverage
          lint: ruff

  Here ``pytest`` and ``coverage`` are installed for every environment *except* ``lint``, while ``ruff`` is only
  installed for ``lint``.

- **Multi-factor conditions with negation**: you can combine positive and negative factors:

  .. code-block:: ini

      [testenv]
      deps =
          # installed only when both "django" and "mysql" factors are present
          django-mysql: PyMySQL
          # installed for all envs except those with the "slow" factor
          !slow: pytest-timeout
          # installed when either "3.12" or "3.13" factor is present, but not "minimal"
          !minimal-3.12,!minimal-3.13: hypothesis

- **Factor-conditional commands**: factor conditions work in any multi-line setting, not just ``deps``:

  .. code-block:: ini

      [testenv]
      commands =
          pytest tests
          coverage: coverage report --fail-under=80

  The ``coverage report`` command only runs in environments whose name contains the ``coverage`` factor (e.g.
  ``3.13-coverage``).

- **Default fallback**: when *all* lines in a setting are conditional and none match the current environment, the
  setting falls back to its default value. For example:

  .. code-block:: ini

      [testenv]
      base_python =
          py312: python3.12
          py313: python3.13

  If you run an environment named ``lint`` (which contains neither the ``py312`` nor ``py313`` factor), ``base_python``
  falls back to the default -- derived from the environment name -- rather than becoming an empty string. This applies
  to any configuration key, not just ``base_python``.

.. _generative-environment-list:

Generative environment list
===========================

If you have a large matrix of dependencies, python versions and/or environments you can use a generative :ref:`env_list`
and conditional settings to express that in a concise form:

.. tab:: TOML

    .. code-block:: toml

        env_list = [
            "lint",
            { product = [
                { prefix = "py3", start = 9, stop = 11 },
                ["django41", "django40"],
                ["sqlite", "mysql"],
            ] },
        ]

        [env_run_base]
        deps = [
            { replace = "if", condition = "factor.django41", then = ["Django>=4.1,<4.2"], extend = true },
            { replace = "if", condition = "factor.django40", then = ["Django>=4.0,<4.1"], extend = true },
            { replace = "if", condition = "factor.py311 and factor.mysql", then = ["PyMySQL"], extend = true },
            { replace = "if", condition = "factor.py311 or factor.py310", then = ["urllib3"], extend = true },
            { replace = "if", condition = "(factor.py311 or factor.py310) and factor.sqlite", then = ["mock"], extend = true },
        ]

.. tab:: INI (deprecated)

    .. code-block:: ini

        [tox]
        env_list = py3{9-11}-django{41,40}-{sqlite,mysql}

        [testenv]
        deps =
            django41: Django>=4.1,<4.2
            django40: Django>=4.0,<4.1
            py311-mysql: PyMySQL
            py311,py310: urllib3
            py{311,310}-sqlite: mock

This will generate the following tox environments (plus ``lint``):

.. code-block:: shell

    > tox l
    default environments:
    py39-django41-sqlite  -> [no description]
    py39-django41-mysql   -> [no description]
    py39-django40-sqlite  -> [no description]
    py39-django40-mysql   -> [no description]
    py310-django41-sqlite -> [no description]
    py310-django41-mysql  -> [no description]
    py310-django40-sqlite -> [no description]
    py310-django40-mysql  -> [no description]
    py311-django41-sqlite -> [no description]
    py311-django41-mysql  -> [no description]
    py311-django40-sqlite -> [no description]
    py311-django40-mysql  -> [no description]

INI expansion syntax
--------------------

Both enumerations (``{1,2,3}``) and numerical ranges (``{1-3}``) are supported, and can be mixed together:

.. code-block:: ini

    [tox]
    env_list = py3{8-10, 11, 13-14}

    [testenv]
    deps =
        py{310,311-314}: urllib3
    setenv =
        py{310,311-314}: FOO=bar

will create the following envs:

.. code-block:: shell

    > tox l
    default environments:
    py38  -> [no description]
    py39  -> [no description]
    py310 -> [no description]
    py311 -> [no description]
    py313 -> [no description]
    py314 -> [no description]

Negative ranges will also be expanded (``{3-1}`` -> ``{3,2,1}``). Non-numerical open ranges such as ``{a-}`` and
``{-b}`` will not be expanded.

A range is recognized only where an environment or a brace item starts, so numbers following a name, a dot or a ``-``
stay part of it: ``py313-django4-2`` and ``py-django-4-2`` each name one environment, and ``3.10-2`` keeps its version.
Write ``py-django-{4-5}`` for a range after a ``-``. The same rule applies wherever tox reads factors, including ``-e``
on the command line.

Open-ended numerical ranges use bounds derived from the `supported CPython versions
<https://devguide.python.org/versions/>`_ at the time of the tox release:

- ``{10-}`` ends at the latest supported CPython minor version (currently **15**)
- ``{-13}`` starts at the oldest supported CPython minor version (currently **11**)

For a bound from 300 through 399, tox adds 300 to the missing bound regardless of the prefix. For example, ``py{310-}``
expands to ``py3{10,11,12,13,14,15}`` and ``py{-313}`` to ``py3{11,12,13}``. To select a fixed set of environments
across tox releases, specify both bounds.

.. caution::

    Be conscious of the number of significant digits in your range endpoints. A range like ``py{39-314}`` will not do
    what you may expect. (It expands to 275 environment names, ``py39``, ``py40``, ``py41`` … ``py314``.) Instead, use
    ``py3{9-14}``.

TOML ``env_list`` item shapes
-----------------------------

TOML replaces INI's curly-brace expansion with four structured item shapes. Composition happens through these dicts only
— TOML never interprets ``{...}`` inside a string item, so a literal ``"3.{12-14}"`` is the env name ``3.{12-14}``, not
a range.

**Literal string** -- a single environment name.

.. code-block:: toml

    env_list = ["lint", "3.12"]

**Bare range dict** -- a single range axis. Accepts ``prefix``, ``start``, and ``stop``. Omit ``stop`` to expand up to
the latest supported CPython minor version (currently **15**), or omit ``start`` to begin at the oldest (currently
**11**). The bare range dict is equivalent to a single-group ``product`` and is the preferred spelling when there is
only one axis:

.. code-block:: toml

    env_list = [
        { prefix = "3.", start = 10 },
        "lint",
    ]

With both bounds set, tox counts from ``start`` to ``stop`` and includes both. For example, ``{ prefix = "py3", start =
13, stop = 11 }`` generates ``py313``, ``py312``, ``py311`` in that order, just like ``py3{13-11}`` in INI.

``{ prefix = "3.", start = 10 }`` is equivalent to ``3.{10-}`` in INI. For compact names, use ``{ prefix = "py", start =
310 }``, equivalent to ``py{310-}``.

**Bare labeled dict** -- a single-key dict mapping a label to a list of factor values. The label also registers for
``{factor:label}`` substitution (see :ref:`factor-label-substitution`):

.. code-block:: toml

    env_list = [
        { ecosystem = { values = ["oci", "python"], default = "python" } },
    ]

    [env_run_base]
    description = "Sync {factor:ecosystem} artifacts"

    [env.lint]

The description is ``Sync oci artifacts`` in ``oci`` and ``Sync python artifacts`` in ``python``. The ``default`` also
supplies ``python`` in environments outside the list, such as ``lint``. Omit ``default`` to use an empty string when no
factor matches. Bare labeled dicts register their name; numeric labels such as ``{factor:0}`` refer to positions in a
``product`` or ``env_base`` factor list.

**Product dict** -- a Cartesian product of multiple factor groups, joined with ``-``. Each factor group inside
``product`` is itself an array of strings, a range dict, or a labeled dict:

.. code-block:: toml

    env_list = [
        { product = [{ prefix = "3.", start = 12, stop = 14 }, ["django42", "django50"]] },
    ]

An ``exclude`` key removes specific combinations from the product -- a capability not available in INI:

.. code-block:: toml

    env_list = [
        { product = [["3.12", "3.13"], ["django42", "django50"]], exclude = ["3.12-django50"] },
    ]

**Common mistake** -- wrapping a range or labeled dict inside a list factor group. Factor-group lists may only contain
literal strings; range and labeled dicts must appear as sibling entries in the ``product`` array, not nested inside one
of its arrays. The following is rejected with a clear error:

.. code-block:: text

    # wrong — the inner list contains a dict
    env_list = [
        { product = [["min"], [{ prefix = "3.", start = 9, stop = 14 }]] },
    ]

    # right — the range dict is a sibling factor group
    env_list = [
        { product = [["min"], { prefix = "3.", start = 9, stop = 14 }] },
    ]

Generative section names
========================

Suppose you have some binary packages, and need to run tests both in 32 and 64 bits. You also want an environment to
create your virtual env for the developers. This also supports ranges in the same way as generative environment lists.

.. tab:: INI (deprecated)

    .. code-block:: ini

        [testenv]
        base_python =
            py311-x86: python3.11-32
            py311-x64: python3.11-64
        commands = pytest

        [testenv:py311-{x86,x64}-venv]
        envdir =
            x86: .venv-x86
            x64: .venv-x64

    .. code-block:: shell

        > tox l
        default environments:
        py          -> [no description]

        additional environments:
        py311-x86-venv -> [no description]
        py311-x64-venv -> [no description]

.. tab:: TOML

    TOML does not support generative section names. Use :ref:`env_base <env-base-templates>` templates instead:

    .. code-block:: toml

        [env_base.py311-venv]
        factors = [["x86", "x64"]]
        base_python = { replace = "if", condition = "factor.x86", then = "python3.11-32", "else" = "python3.11-64" }
        env_dir = { replace = "if", condition = "factor.x86", then = ".venv-x86", "else" = ".venv-x64" }
        commands = [["pytest"]]

    This generates ``py311-venv-x86`` and ``py311-venv-x64``, equivalent to the INI generative section.

.. _substitution:

***************
 Substitutions
***************

**Value substitution** operates through the ``{...}`` string-substitution pattern. The string inside the curly braces
may reference a global or per-environment config key as described above. A brace group is a reference only when its
content starts with a key or ``[section]key``. For example, ``{"url": "https://example.com"}`` remains text. A ``:``
from a host environment variable never starts a reference's default: with ``DATABASE=x:y`` and no key ``x`` in
``[drivers]``, ``{[drivers]{env:DATABASE}}`` remains text, while ``{[drivers]{env:DATABASE}:sqlite}`` falls back to
``sqlite``.

tox substitutes a key's value when it loads the key, then substitutes expressions in referenced configuration text or
host environment variables. If nested expansion exceeds the depth limit, tox logs one warning for that value and leaves
the remaining references as text. :ref:`set_env` is the exception: tox substitutes each of its values only when it reads
that value, see :ref:`set_env resolution rules <set-env-resolution>`.

Positional arguments, file names matched by ``{glob:PATTERN}`` and ``TOX_FACTOR_<label>`` overrides are data rather than
configuration, so tox inserts them as they are: a ``{...}`` or ``[]`` within them is not a substitution.

In substitutions, the backslash character ``\`` will act as an escape when preceding ``{``, ``}``, ``:``, ``[``, or
``]``, otherwise the backslash will be reproduced literally:

.. tab:: TOML

    .. code-block:: toml

        commands = [
          ["python", "-c", 'print("\{posargs} = \{}".format("{posargs}"))'],
          ["python", "-c", 'print("host: \{}".format("{env:HOSTNAME:host\: not set}")'],
        ]

.. tab:: INI (deprecated)

    .. code-block:: ini

        commands =
          python -c 'print("\{posargs} = \{}".format("{posargs}"))'
          python -c 'print("host: \{}".format("{env:HOSTNAME:host\: not set}")'

Note that any backslashes remaining after substitution may be processed by ``shlex`` during command parsing. On POSIX
platforms, the backslash escapes the following character. On Windows, it escapes quotes and other backslashes;
backslashes before whitespace remain path separators. UNC prefixes retain their leading pair. Single-quoted text is
literal on both platforms. A backslash that ends a substituted value, such as ``{/}``, stays a path separator before a
quote, so ``tests{/}"{env:NAME}"`` and ``tests{/}{posargs}`` remain one argument.

INI splits a command into arguments after substitution. A path reference such as ``{tox_root}`` or ``{env_tmp_dir}``
stays within one argument even if it contains spaces, quotes or backslashes. The same applies to tox-provided scalar
values such as ``{host_python}`` and ``{tox_root_name}``, and to each unquoted entry of a referenced list such as
``{base_python}`` or :ref:`requires`. tox replaces a line break within such a value with a space. A reference inside a
larger word stays in that word, so ``python {tox_root}{/}scripts{/}report.py`` needs no extra quotes. An unquoted
reference to :ref:`deps` or :ref:`constraints`, local or from another section such as ``{[testenv]deps}``, passes each
requirement as one argument with its environment marker, splits pip options as pip does, and drops comments. A string
setting, another key from another section, or an environment variable remains command text when unquoted, so ``shlex``
may split it. Within a quoted argument, a substitution stays in that argument even if its value contains quotes or
backslashes; for example, ``"--title={env:TITLE}"`` remains one argument.

Special substitutions that accept additional colon-delimited ``:`` parameters cannot have a space after the ``:`` at the
beginning of line (e.g. ``{posargs: magic}`` would be parsed as factorial ``{posargs``, having value magic).

.. _environment variable substitutions:

Environment variable substitutions
==================================

If you specify a substitution string like this:

::

    {env:KEY}

then the value will be retrieved as ``os.environ['KEY']`` and replaced with an empty string if the environment variable
does not exist.

Inside a tox environment, tox looks up ``KEY`` in this order:

1. the environment's :ref:`set_env`, unless the substitution sits in the value of ``KEY`` itself,
2. the host environment (``os.environ``),
3. the default, or an empty string without one.

So ``commands = echo {env:FOO}`` prints the ``set_env`` value of ``FOO`` when the environment sets one.

In an inline :ref:`deps` or :ref:`constraints` entry, a direct ``{env:NAME}`` substitution from the host environment
keeps ``${OTHER}`` text unchanged when tox builds pip arguments. A TOML ``replace = "env"`` table and a TOML reference
to the loaded entry retain that behavior. Text supplied by a host variable through :ref:`set_env` does too, including a
substitution default. Paths such as ``{work_dir}``, positional arguments and file names matched by globs also keep
``${OTHER}`` literal. A ``${NAME}`` reference written in the dependency entry, including a default there, still expands.

Environment variable substitutions with default values
======================================================

If you specify a substitution string like this:

::

    {env:KEY:DEFAULTVALUE}

then the value will be retrieved as ``os.environ['KEY']`` and replaced with DEFAULTVALUE if the environment variable
does not exist.

If you specify a substitution string like this:

::

    {env:KEY:}

then the value will be retrieved as ``os.environ['KEY']`` and replaced with an empty string if the environment variable
does not exist.

Substitutions can also be nested. In that case they are expanded starting from the innermost expression:

::

    {env:KEY:{env:DEFAULT_OF_KEY}}

the above example is roughly equivalent to ``os.environ.get('KEY', os.environ['DEFAULT_OF_KEY'])``

Interactive shell substitution
==============================

.. versionadded:: 3.4.0

It's possible to inject a config value only when tox is running in interactive shell (standard input):

::

    {tty:ON_VALUE:OFF_VALUE}

The first value is the value to inject when the interactive terminal is available, the second value is the value to use
when it's not (optional). A good use case for this is e.g. passing in the ``--pdb`` flag for pytest.

.. _command positional substitution:

.. _positional substitution:

Substitutions for positional arguments in commands
==================================================

.. versionadded:: 1.0

If you specify a substitution string like this:

::

    {posargs:DEFAULTS}

then the value will be replaced with positional arguments as provided to the tox command:

::

    tox arg1 arg2

In this instance, the positional argument portion will be replaced with ``arg1 arg2``. If no positional arguments were
specified, the value of DEFAULTS will be used instead. If DEFAULTS contains other substitution strings, such as
``{env:*}``, they will be interpreted. The positional arguments themselves are passed through literally, so the command
receives ``{env:HOME}`` for ``tox run -- '{env:HOME}'``. Only the TOML ``posargs`` replacement can opt in to
substituting them, with ``substitute = true``.

Use a double ``--`` if you also want to pass options to an underlying test command, for example:

::

    tox run -e 3.14 -- --opt1 ARG1

will make the ``--opt1 ARG1`` appear in all test commands where ``[]`` or ``{posargs}`` was specified. By default, tox
rewrites an existing relative path to keep it pointing at the same entry after :ref:`change_dir`. Options, URLs, bare
command names and bare executable first positional values are exceptions described under :ref:`args_are_paths`.

When an INI value uses ``{posargs}``, tox replaces line breaks within each positional argument with spaces before
quoting it. INI command and list values use line breaks to separate entries. The same replacement applies to TOML
strings containing ``{posargs}``; a TOML ``replace = "posargs"`` table keeps line breaks in the argument.

.. _glob substitution:

Glob pattern substitution
=========================

.. versionadded:: 4.40

You can expand glob/wildcard patterns to matching file paths:

::

    {glob:PATTERN}

Matches are sorted and returned as a space-separated string. An unquoted glob substitution in an INI command passes each
match as one argument, including file names with blanks or quotes. Quoting the whole substitution joins the matches into
one argument. If no files match, the result is an empty string. You can provide a default value for when no files match:

::

    {glob:PATTERN:DEFAULT}

Relative patterns are resolved against ``tox_root``. Use ``**`` for recursive matching across directories.

.. tab:: TOML

    .. code-block:: toml

        [env.A]
        commands = [["twine", "upload", "{glob:dist/*.whl}"]]

    Or using the TOML dict syntax (see :ref:`pyproject-toml-native`):

    .. code-block:: toml

        [env.A]
        commands = [["twine", "upload", { replace = "glob", pattern = "dist/*.whl", extend = true }]]

.. tab:: INI (deprecated)

    .. code-block:: ini

        [testenv]
        commands = twine upload {glob:dist/*.whl}
        deps = {glob:requirements/*.txt:requirements.txt}

Other substitutions
===================

- ``{:}`` -- replaced with ``os.pathsep`` (``:`` on POSIX, ``;`` on Windows). Useful for building ``PATH``-like values:
  ``set_env = PYTHONPATH={tox_root}/src{:}{tox_root}/lib``.
- ``{/}`` -- replaced with ``os.sep`` (``/`` on POSIX, ``\`` on Windows). Useful for cross-platform paths: ``commands =
  pytest {tox_root}{/}tests{/}unit``.

.. _substitution-reference:

Substitution quick reference
============================

The following table lists all available substitution variables. These can be used as inline replacement objects in TOML
or via ``{name}`` in INI.

.. list-table::
    :widths: 30 70
    :header-rows: 1

    - - Substitution
      - Description
    - - ``{tox_root}`` / ``{toxinidir}``
      - The directory where the configuration file is located (project root).
    - - ``{tox_root_name}``
      - Name of the project root directory (the last path component of ``{tox_root}``).
    - - ``{home}``
      - The current user's home directory.
    - - ``{work_dir}`` / ``{toxworkdir}``
      - The tox working directory (default: ``{tox_root}/.tox``).
    - - ``{temp_dir}``
      - Temporary directory for tox (default: ``{work_dir}/.tmp``).
    - - ``{env_name}`` / ``{envname}``
      - Name of the current tox environment (e.g. ``3.13``, ``lint``).
    - - ``{env_dir}`` / ``{envdir}``
      - Directory of the current environment (default: ``{work_dir}/{env_name}``).
    - - ``{env_tmp_dir}`` / ``{envtmpdir}``
      - Temporary directory for the current environment (default: ``{env_dir}/tmp``).
    - - ``{env_log_dir}`` / ``{envlogdir}``
      - Log directory for the current environment (default: ``{env_dir}/log``).
    - - ``{env_bin_dir}`` / ``{envbindir}``
      - Binary directory of the virtual environment (e.g. ``{env_dir}/bin``).
    - - ``{env_python}`` / ``{envpython}``
      - Path to the Python executable in the virtual environment.
    - - ``{env_site_packages_dir}`` / ``{envsitepackagesdir}``
      - Pure-python site-packages directory (purelib) of the virtual environment.
    - - ``{env_site_packages_dir_plat}`` / ``{envsitepackagesdir_plat}``
      - Platform-specific site-packages directory (platlib) of the virtual environment.
    - - ``{base_python}`` / ``{basepython}``
      - The configured base Python interpreter.
    - - ``{py_dot_ver}``
      - Major.Minor version of the environment Python (e.g. ``3.14``).
    - - ``{py_impl}``
      - Python implementation name in lowercase (e.g. ``cpython``, ``pypy``).
    - - ``{py_free_threaded}``
      - ``True`` if the environment Python is a free-threaded build, else ``False``.
    - - ``{py_debug}``
      - ``True`` if the environment Python is a debug (``Py_DEBUG``) build, else ``False``.
    - - ``{env:KEY}`` / ``{env:KEY:DEFAULT}``
      - Value of environment variable ``KEY``, with optional default.
    - - ``{posargs}`` / ``{posargs:DEFAULTS}``
      - Positional arguments passed after ``--``, with optional defaults.
    - - ``{tty:ON:OFF}``
      - ``ON`` value when running in an interactive terminal, ``OFF`` otherwise.
    - - ``{glob:PATTERN}`` / ``{glob:PATTERN:DEFAULT}``
      - Expand glob pattern to matching file paths (space-separated, sorted). Relative paths resolve against
        ``tox_root``.
    - - ``{/}``
      - OS path separator (``/`` or ``\``).
    - - ``{:}``
      - OS path list separator (``:`` or ``;``).
    - - ``{[section]key}``
      - Value of ``key`` from an INI section or a :ref:`TOML table <toml-string-references>`.

For TOML-specific replacement syntax (``replace = "ref"``, ``replace = "posargs"``, ``replace = "env"``, ``replace =
"glob"``, ``replace = "if"``), see :ref:`pyproject-toml-native`.
