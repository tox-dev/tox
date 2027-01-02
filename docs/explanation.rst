##########
 Concepts
##########

**********
 Overview
**********

tox is an environment orchestrator. Use it to define how to set up and execute various tools on your projects. The tool
can set up environments for and invoke:

- test runners (such as :pypi:`pytest`),
- linters (e.g., :pypi:`ruff`),
- formatters (for example :pypi:`black` or :pypi:`isort`),
- documentation generators (e.g., :pypi:`Sphinx`),
- build and publishing tools (e.g., :pypi:`build` with :pypi:`twine`),
- ...

For a step-by-step introduction, see the :doc:`tutorial/getting-started` tutorial. For practical recipes, see
:doc:`how-to/usage`.

*****************
 System overview
*****************

Below is a graphical representation of the tox lifecycle:

.. mermaid::

    flowchart TD
        start(( )) --> config[Load configuration]

        config --> envloop

        subgraph envloop [for each selected environment]
            direction TB
            create[Create environment]
            create --> depmode{pylock set?}
            depmode -- yes --> pylock[Install from pylock.toml]
            depmode -- no --> deps[Install deps + dependency groups]
            pylock --> pkg{package project?}
            deps --> pkg
            pkg -- yes --> build[Build and install package]
            pkg -- no --> extra
            build --> extra[Run extra_setup_commands]
            extra --> cmds
            cmds[Run commands]
        end

        cmds --> report[Report results]
        report --> done(( ))

        classDef configStyle fill:#dbeafe,stroke:#3b82f6,stroke-width:2px,color:#1e3a5f
        classDef envStyle fill:#dcfce7,stroke:#22c55e,stroke-width:2px,color:#14532d
        classDef pkgStyle fill:#ffedd5,stroke:#f97316,stroke-width:2px,color:#7c2d12
        classDef setupStyle fill:#fde68a,stroke:#fbbf24,stroke-width:2px,color:#78350f
        classDef cmdStyle fill:#ede9fe,stroke:#8b5cf6,stroke-width:2px,color:#3b0764
        classDef reportStyle fill:#ccfbf1,stroke:#14b8a6,stroke-width:2px,color:#134e4a
        classDef decisionStyle fill:#fef9c3,stroke:#eab308,stroke-width:2px,color:#713f12
        classDef pylockStyle fill:#e0e7ff,stroke:#6366f1,stroke-width:2px,color:#312e81

        class config configStyle
        class create,deps envStyle
        class build pkgStyle
        class extra setupStyle
        class cmds cmdStyle
        class report reportStyle
        class depmode,pkg decisionStyle
        class pylock pylockStyle

The primary tox states are:

1. **Configuration:** load tox configuration files (such as ``tox.toml``, ``tox.ini``, ``pyproject.toml`` and
   ``toxfile.py``) and merge it with options from the command line plus the operating system environment variables.
   Configuration is loaded lazily -- individual environment settings are only read when that environment is used.
2. **Environment**: for each selected tox environment (e.g. ``3.13``, ``lint``) do:

   1. **Creation**: create a fresh environment; by default :pypi:`virtualenv` is used, but configurable via
      :ref:`runner`. For ``virtualenv`` tox will use the `virtualenv discovery logic
      <https://virtualenv.pypa.io/en/stable/how-to/usage.html#select-a-python-version>`_ where the python specification
      is defined by the tox environments :ref:`base_python` (if not set will try to extract it from the environment
      name, then fall back to :ref:`default_base_python`, and finally to the Python running tox). The specification can
      include a CPU architecture suffix (e.g. ``cpython3.12-64-arm64``) to constrain discovery to a specific ISA — the
      architecture is derived from :func:`python:sysconfig.get_platform` and validated after discovery. This is created
      at first run only to be reused at subsequent runs. tox recreates the environment when its Python version changes,
      a dependency is removed, or the environment moves to a different :ref:`env_dir`. To force recreation, run tox with
      the :ref:`recreate` flag (``-r``). When recreation occurs, any :ref:`recreate_commands` run inside the old
      environment before its directory is removed -- this lets tools like pre-commit clean their external caches.
      Failures in these commands are logged as warnings but never block the recreation.
   2. **Install dependencies** (optional): install the environment dependencies. When :ref:`pylock` is set, tox installs
      locked dependencies from the :PEP:`751` lock file (filtered by extras, dependency groups, and platform markers).
      Otherwise, it installs :ref:`deps` and :ref:`dependency_groups`. By default ``pip`` is used to install packages,
      however one can customize this via ``install_command``.
   3. **Packaging** (optional): create a distribution of the current project (see :ref:`packaging` below).

   Steps 2 and 3 can be selectively skipped with CLI flags:

   - ``--skip-pkg-install`` skips step 3 only (packaging and package installation), while still installing dependencies.
   - ``--skip-env-install`` skips both steps 2 and 3 entirely, reusing the environment as-is. This is useful when
     working offline or when the environment is already fully set up from a previous run. See :ref:`skip-env-install`
     for practical usage.

   4. **Extra setup commands** (optional): run the :ref:`extra_setup_commands` specified. These execute after all
      installations complete but before test commands, and run during the ``--notest`` phase.
   5. **Commands**: run the specified commands in the specified order. Whenever the exit code of any of them is not
      zero, stop and mark the environment failed. When you start a command with a dash character, the exit code will be
      ignored. If :ref:`commands_retry` is set, failed commands are retried up to the configured number of times before
      being treated as a failure.

3. **Report** print out a report of outcomes for each tox environment:

   .. code-block:: bash

       ____________________ summary ____________________
       3.13: commands succeeded
       ERROR:   3.12: commands failed

   When a run succeeds, tox prints ``congratulations :)`` and returns exit code ``0``. If tox cannot write a requested
   ``--result-json`` file, the run fails even if the environments succeeded.

Environment variable handling
=============================

tox takes care of environment variable isolation. By default, it removes system environment variables not specified via
:ref:`pass_env` and alters the ``PATH`` variable so that commands resolve within the current active tox environment.
External commands need to be explicitly allowed via :ref:`allowlist_externals`.

**Evaluation order**: tox composes the environment for command execution in this order:

1. **pass_env** -- glob patterns are matched against the host ``os.environ``. Matching variables are passed through.
2. **disallow_pass_env** -- exclusion patterns are applied to remove specific variables after ``pass_env`` expansion.
3. **PATH** -- tox prepends the virtual environment's binary directory to ``PATH``, so commands resolve inside the
   virtualenv first.
4. **set_env** -- these values override the host variables. When you set ``PATH``, tox prepends the environment's binary
   directory to your value. An empty value leaves only the binary directory on the search path. On Windows this also
   applies to spellings such as ``Path`` and ``path``.
5. **Injected variables** -- tox adds ``TOX_ENV_NAME``, ``TOX_WORK_DIR``, ``TOX_ENV_DIR``, ``VIRTUAL_ENV``,
   ``PIP_USER=0``, and ``PYTHONIOENCODING=utf-8``. These cannot be overridden.

tox also uses this environment when expanding ``${NAME}`` in dependency entries, requirement files, and constraint
files. A variable absent from the composed environment stays literal; ``disallow_pass_env`` can exclude it, and
``set_env`` can define it after that exclusion.

For example, this configuration makes commands look first in :ref:`env_bin_dir`, then in ``/usr/local/bin``, and finally
on the host's ``PATH``:

.. tab:: TOML

    .. code-block:: toml

       [env_run_base]
       set_env.PATH = "/usr/local/bin{:}{env:PATH}"

.. tab:: INI (deprecated)

    .. code-block:: ini

       [testenv]
       set_env =
           PATH = /usr/local/bin{:}{env:PATH}

**Conditional environment variables**: in INI, ``set_env`` supports PEP 508-style markers separated by ``;`` to
conditionally set variables based on platform:

.. code-block:: ini

    [testenv]
    set_env =
        COVERAGE_FILE = {work_dir}/.coverage.{env_name}
        LDFLAGS = -L/usr/local/lib ; sys_platform == "darwin"

Because ``;`` starts the marker, a value that needs a literal semicolon escapes it as ``\;``. If the text after a bare
semicolon is not a valid marker, tox reports the key and the escape:

.. code-block:: ini

    [testenv]
    set_env =
        WINDOWS_PATH = C:\tools\;C:\bin

TOML ``set_env`` tables keep the marker in a separate ``marker`` field, so their values need no escaping. The escape
still applies to ``--override env_run_base.set_env+=...`` in a TOML project, because an override is a line of text.

.. _set-env-two-phases:

Why set_env resolves values late
--------------------------------

Most keys resolve in one step: tox loads the key, substitutes its text, and caches the result. ``set_env`` cannot work
that way, because its values refer to each other. ``DATA = {env:BASE}/data`` needs ``BASE``, which may come from a later
line, an environment file, or a section another environment includes. tox splits ``set_env`` in two phases:

1. **Structure**, when tox loads the environment. tox collects every key: lines written in place, ``file|`` entries,
   included sections and TOML ``ref`` tables. It leaves the values as written.
2. **Values**, when something reads a key. tox substitutes that one value, and an ``{env:...}`` inside it can read any
   key from phase one.

Earlier releases substituted the values of an included INI section, and ``{ replace = "env" }`` tables in TOML, during
phase one, before the keys they referred to existed. They read the host variable instead, so an environment that
included a section could end up with different values than the section itself.

The precedence rule, own lines over included sections and later includes over earlier ones, matches what writing the
included lines in place gives, and it applies the same way at every depth so a nested section cannot override the
section that includes it. Cycles cannot resolve in either phase, so tox reports them with the chain of keys or sections
instead of picking a value.

.. _conditional-values-explained:

Conditional value evaluation
============================

.. versionadded:: 4.40

.. versionchanged:: 4.50

    Added ``factor['NAME']``/``env['VAR']`` subscript syntax and ``env_name`` variable.

TOML configurations support ``replace = "if"`` to conditionally select values at configuration load time. The
``condition`` field accepts expressions that are parsed using Python's ``ast`` module and evaluated against the host
``os.environ``.

The expression language supports:

- ``env.VAR`` -- resolves to the value of the environment variable ``VAR``, or empty string if unset. An empty string is
  falsy, any non-empty string is truthy.
- ``env['VAR']`` -- same as ``env.VAR``, useful when the variable name needs to be in a string.
- ``factor.NAME`` -- resolves to ``True`` if ``NAME`` is a factor in the environment name or platform, ``False``
  otherwise.
- ``factor['NAME']`` -- same as ``factor.NAME``, for names that aren't valid Python identifiers. Use this for version
  numbers like ``factor['3.14']`` since ``factor.3.14`` would be a syntax error.
- ``env_name`` -- the full environment name as a string (e.g., ``test-3.14``). Use for exact name matching.
- ``'literal'`` -- a string literal for comparison.
- ``==``, ``!=`` -- string equality and inequality.
- ``and``, ``or``, ``not`` -- boolean combinators with standard Python precedence.

Conditions are evaluated before ``set_env`` is applied. The ``env.VAR`` lookup reads directly from ``os.environ``, not
from the tox ``set_env`` configuration. This avoids circular dependencies -- a ``set_env`` value can use ``replace =
"if"`` to check a host variable without triggering a recursive load.

Both ``then`` and ``else`` values are processed through the normal TOML replacement pipeline, so they can contain nested
substitutions like ``{env_name}`` or ``{ replace = "env", ... }``. Only the selected branch is evaluated.

For syntax details and examples, see :ref:`conditional-value-reference`. For practical recipes, see
:ref:`howto_conditional_values`.

Dependency change detection
===========================

tox discovers package dependency changes (via :PEP:`621` or :PEP:`517`
``prepare_metadata_for_build_wheel``/``build_wheel`` metadata). When new dependencies are added they are installed on
the next run. When a dependency is removed the entire environment is automatically recreated. This also works for
``requirements`` files within :ref:`deps`. Turning :ref:`pip_pre` on or off also recreates the environment, as pip would
otherwise keep the versions it already installed. So does adding, changing or dropping a ``--force-dep`` requirement in
an environment that lists :ref:`deps`. In most cases you should never need to use the ``--recreate`` flag -- tox detects
changes and applies them automatically.

.. _pylock-explanation:

Lock file installation (PEP 751)
================================

.. versionadded:: 4.44

The :ref:`pylock` setting installs dependencies from a :PEP:`751` lock file (``pylock.toml``). It is mutually exclusive
with :ref:`deps` — a lock file already contains all transitive dependencies with exact versions, so mixing both sources
would create conflicts. Lock files differ from ``deps`` in that every dependency is already resolved — the file contains
exact versions, markers, and artifact URLs for every package.

The top-level ``requires-python`` and ``environments`` fields apply to the whole lock file. For example, if
``requires-python = ">=3.12"``, tox rejects the lock file for a Python 3.11 environment even when tox itself runs on
Python 3.12. If only one package sets ``requires-python = ">=3.12"``, tox skips that package on Python 3.11 and installs
the other matching packages.

**Extras and dependency groups:** lock files can declare ``extras`` and ``dependency-groups`` at the top level, with
per-package markers like ``'docs' in extras`` or ``'dev' in dependency_groups``. Use the existing :ref:`extras` and
:ref:`dependency_groups` settings to select which groups to include — tox evaluates these markers together with platform
markers (``sys_platform``, ``python_version``, etc.) against the **target** Python interpreter (not the host running
tox) to filter packages at install time. When no dependency groups are selected, the groups listed in the lock file's
``default-groups`` are used, as :PEP:`751` specifies.

**How it works today:** pip does not yet support installing from ``pylock.toml`` directly. tox parses the lock file
using the ``packaging.pylock`` module, evaluates markers to filter packages, writes matching packages to a temporary
UTF-8 requirements file (``{env_dir}/pylock.txt``), and passes it to pip with ``--no-deps``. The ``--no-deps`` flag
prevents pip from re-resolving transitive dependencies, ensuring the exact versions from the lock file are installed.
pip gets files on PyPI from the index you configured. For locked files elsewhere, tox writes a page with links to them
(``{env_dir}/pylock.html``) and passes it to pip with ``--find-links``. When every package tox installs from the lock
has a hash, pip runs in hash-checking mode and each link carries its sha256, sha384 or sha512 hash, so pip installs the
locked file even if the index has another with the same name and version. With ``PIP_NO_INDEX`` or ``--no-index`` in
``install_command``, the page has only the local files. tox does not read ``no-index`` from ``pip.conf``, so set
``PIP_NO_INDEX=1`` too for offline installs of files locked elsewhere.

tox rejects whitespace and control characters in source and hash fields written to the pip requirements file because
those characters could add another requirement or pip option. A VCS ``requested-revision`` remains informational;
``commit-id`` selects the installed source. The check also covers values of ``${VAR}`` references using the environment
passed to pip. These values must also omit the URL fragment delimiter (``#``) so the lock file controls the fragment.
Safe references stay in the requirements file, and changing a referenced value reinstalls the locked packages.

**Plugin support:** the ``Pylock`` object is passed through the ``tox_on_install`` plugin hook. Installer plugins can
inspect it via ``isinstance(arguments, Pylock)`` and handle lock files natively (e.g. ``uv pip install --pylock``)
instead of relying on the transpile path.

**Future:** when pip gains native ``pylock.toml`` support, the transpile step will be replaced with a direct pip
invocation. No configuration changes will be needed.

**Change detection** works the same as for ``deps``: tox caches the resolved requirements. When packages are added, only
the new ones are installed. When packages are removed, the environment is recreated.

.. _pep723-explanation:

Inline script metadata (PEP 723)
================================

.. versionadded:: 4.52

:PEP:`723` lets Python scripts declare their dependencies and required Python version directly in comments at the top of
the file:

.. code-block:: python

    # /// script
    # requires-python = ">=3.12"
    # dependencies = ["requests>=2.31", "rich"]
    # ///

    import requests
    from rich import print

    print(requests.get("https://httpbin.org/get").json())

The ``virtualenv-pep-723`` runner reads this metadata so that a tox environment needs only a ``runner`` and ``script``
key — no ``deps`` or ``base_python`` duplication. Both ``requires-python`` and ``dependencies`` are optional per the PEP
723 spec; omitting ``requires-python`` uses the host Python, and omitting ``dependencies`` installs nothing. Removing
the last dependency from a previously used script recreates its environment on the next run.

Before installing, tox checks that ``dependencies`` is a list of valid :PEP:`508` requirement strings. Invalid entries
fail before tox passes the dependencies to pip. ``--skip-env-install`` bypasses installation and this check.

**How it differs from the default runner:** the ``virtualenv-pep-723`` runner skips ``PythonRun`` in the class
hierarchy. Config keys like ``deps``, ``extras``, ``dependency_groups``, and ``pylock`` are structurally absent — they
do not exist for this runner. Packaging is unconditionally disabled since scripts are not packages. Setting
``base_python`` explicitly is rejected to prevent conflicts with the script's ``requires-python`` specifier.

**Python version resolution:** the runner uses the normal Python discovery (env name factors, ``.python-version`` files,
or the host Python running tox). When ``requires-python`` is present, tox validates that the discovered Python satisfies
the constraint and fails with a clear error if it does not. This works correctly with free-threaded interpreters and
avoids forcing an unnecessarily old Python version.

**Plugin support:** the ``Pep723Mixin`` class at ``tox.tox_env.python.pep723`` contains all the PEP 723 logic
independent of the venv backend. Third-party plugins (e.g. tox-uv) can compose it with their own venv implementation
without duplicating code.

Open-ended range bounds
=======================

Both INI and TOML support generative environment lists with open-ended ranges. INI uses curly-brace syntax
(``3.{10-}``), while TOML uses range dicts that appear directly in ``env_list`` (``{ prefix = "3.", start = 10 }``) --
no ``product`` wrapper is needed for a single axis. Instead of probing the system for available interpreters (which
would be slow and environment-dependent), tox tracks the `supported CPython versions
<https://devguide.python.org/versions/>`_ via two constants:

- ``LATEST_PYTHON_MINOR_MIN`` -- the oldest supported CPython minor version (currently **11**, for Python 3.11)
- ``LATEST_PYTHON_MINOR_MAX`` -- the latest supported CPython minor version (currently **15**, for Python 3.15)

Each tox release sets these bounds. A right-open range ``{10-}`` ends at ``LATEST_PYTHON_MINOR_MAX``. A left-open range
``{-13}`` starts at ``LATEST_PYTHON_MINOR_MIN``. If the range would be empty, tox keeps the explicit bound. For example,
``{16-}`` yields ``16`` until a tox release raises ``LATEST_PYTHON_MINOR_MAX`` to 16.

A bound from 300 through 399 already includes the Python major version, so tox adds 300 to the missing bound. For
example, ``py{310-}`` ends at ``py315``, and ``py{-312}`` starts at ``py311``. Only the number matters. The prefix can
be anything, so ``db{-312}`` also starts at ``db311``.

This design is deterministic and fast -- the expansion happens at configuration load time with no I/O -- while keeping
environment lists future-proof across tox upgrades. Environments for interpreters not installed on the system are
naturally skipped by the :ref:`skip_missing_interpreters` setting.

Why TOML composes with structured dicts instead of a string DSL
---------------------------------------------------------------

INI's ``py3{10-14}-django{42,50}`` expression is a compact mini-language that parses curly-brace groups and numeric
ranges out of the string itself. TOML deliberately does not do this. String items in ``env_list`` are always literal
environment names; composition happens exclusively through structured dicts (range, labeled, and ``product``).

This keeps the contract between configuration and parser minimal: TOML already handles quoting, escaping, and types, so
there is no second grammar to learn and no ambiguity between "env name that happens to contain braces" and
"expand-this-pattern". It also keeps the loader trivial — there is no string expansion pass, no recursive brace
tokeniser, and no interaction with tox's other ``{...}`` substitutions (``{env_name}``, ``{posargs}``,
``{factor:label}``). New matrix ergonomics are added by introducing a new dict shape, not by growing the DSL inside
strings.

Environment templates (``env_base``)
====================================

tox provides three levels for configuring environments:

1. **``env_run_base``** -- global defaults inherited by all run environments. Use this when every environment shares the
   same setting (e.g. a common ``deps`` or ``commands``).
2. **``env_base.{name}``** -- named templates that generate multiple environments from factor combinations. Use this
   when a group of environments shares configuration but differs from other groups. The ``factors`` key defines which
   environments to generate via Cartesian product; all other keys in the section become the template's defaults.
3. **``env.{name}``** -- explicit per-environment configuration. Use this for one-off environments (like ``lint``) or to
   override specific settings in a generated environment.

The inheritance chain resolves bottom-up: ``env.{name}`` > ``env_base.{template}`` > ``env_run_base``. A setting in
``env.{name}`` shadows the same setting in ``env_base``, which in turn shadows ``env_run_base``.

Templates themselves are not runnable environments -- they exist only to define shared configuration. Only the generated
environments (template name + factor suffix) appear in ``tox list`` and can be run.

Nesting a group under a name labels it. That works for a list and for a range alike. The alternative was a ``label`` key
sitting beside ``prefix``, ``start`` and ``stop``, which suits a range but has nowhere to live in a plain list. It would
have labeled one shape and left the other out. Nesting covers both with one rule: a single-key table names the group,
and the value describes its factors. Adding a shape later means describing another value, not teaching every earlier
shape one more key.

A labeled factor value is part of the environment name, so ``tox run -e test-3.14-django50`` means one thing. That
leaves no way to name a version the matrix does not list on the command line, since ``>=4.2,<4.3`` cannot be a factor.
Set ``TOX_FACTOR_<label>`` instead, which leaves the name alone. tox runs the environment the matrix generated, and only
``{factor:label}`` resolves elsewhere. The cost is a name that no longer records everything about the run, so the
override suits a one-off check rather than a recorded configuration.

For the configuration reference, see :ref:`env-base-templates`. For practical recipes, see :ref:`howto_env_base_matrix`.

Overrides and substitution
==========================

tox receives an override as one command line string, whatever the configuration file format, so it converts the value
with the ini string rules rather than the TOML ones. That is why ``-x env_run_base.commands=pytest tests`` works in a
TOML project even though the file itself spells commands as a list of lists.

tox still runs the value through the substitution pass of the loader it overrides, so ``{posargs}`` and ``{env:VAR}``
resolve inside it. Skipping that pass would make an override the one place in tox where a ``{...}`` reference means
nothing, and a command overridden for a single run would stop forwarding the arguments given to it with no sign that it
had.

.. _work-dir-placement:

Work directory placement
========================

Everything tox generates lives under one directory, :ref:`work_dir`: the virtual environments, their logs, packaging
artifacts, and the provisioned tox itself when :ref:`auto-provisioning` kicks in. The default is ``.tox`` next to the
configuration file, which makes a project self-contained: deleting the checkout deletes its environments, and two
checkouts of the same project never share state.

Placing environments in the tree also has costs. Editor indexers and file watchers crawl the virtual environments unless
told otherwise, and backup or cloud-sync tools pick up thousands of files tox can regenerate at will. A project on a
network or otherwise slow filesystem drags each environment operation down with it too. In those situations move the
environments to a per-project directory under your home folder, the way ``virtualenvwrapper`` centralizes its virtual
environments; the ``{home}`` and ``{tox_root_name}`` substitutions in :ref:`work_dir` express this without hard-coding a
path.

The trade-off mirrors the benefit of the default: ``{tox_root_name}`` is only the name of the project directory, so two
projects checked out under the same name resolve to the same work directory, and removing a checkout leaves its
environments behind until you delete them yourself. For the recipe, see :ref:`howto_out_of_tree_envs`.

***************
 Main features
***************

- **automation of tedious Python related test activities**
- **test your Python package against many interpreter and dependency configurations**

  - automatic customizable (re)creation of :pypi:`virtualenv` test environments
  - installs your project into each virtual environment
  - test-tool agnostic: runs pytest, unittest, or any other test runner

- **plugin system** to modify tox execution with simple hooks
- uses :pypi:`pip` and :pypi:`virtualenv` by default; plugins can replace either
- **cross-Python compatible**: tox requires CPython 3.11 and higher, but it can create environments for older versions.
  Special configuration might be required: :ref:`eol-version-support`.
- **cross-platform**: Windows, macOS and Unix style environments
- **full interoperability with devpi**: is integrated with and is used for testing in the :pypi:`devpi` system, a
  versatile PyPI index server and release managing tool
- **concise reporting** about tool invocations and configuration errors
- supports using different / multiple PyPI index servers

.. _packaging:

***********
 Packaging
***********

tox builds projects in a :PEP:`518` compatible virtual environment and communicates with the build backend according to
the interface defined in :PEP:`517` and :PEP:`660`. To define package build dependencies and specify the build backend
to use, create a ``pyproject.toml`` at the root of the project. For example to use hatch:

.. code-block:: toml

    [build-system]
    build-backend = "hatchling.build"
    requires = ["hatchling>=0.22", "hatch-vcs>=0.2"]

Package modes
=============

The :ref:`package` configuration controls how the project is packaged:

.. mermaid::

    flowchart TD
        pkg{package setting}
        pkg -- sdist --> sdist[sdist — default]
        pkg -- wheel --> wheel[wheel — faster install]
        pkg -- sdist-wheel --> sdistwheel[sdist-wheel — build wheel from sdist]
        pkg -- editable --> editable[editable — PEP 660]
        pkg -- editable-legacy --> legacy[editable-legacy — pip -e]
        pkg -- skip --> skip[skip — no packaging]
        pkg -- external --> external[external — provided]

        sdist --> env_pkg[build env: .pkg]
        wheel --> env_wheel[build env: .pkg-cpython313]
        sdistwheel --> env_pkg[sdist in: .pkg]
        sdistwheel --> env_wheel2[wheel in: .pkg-cpython313]
        editable --> env_wheel
        legacy --> env_pkg
        skip --> no_env[no build env]
        external --> no_env

        classDef decisionStyle fill:#fef9c3,stroke:#eab308,stroke-width:2px,color:#713f12
        classDef pkgStyle fill:#ffedd5,stroke:#f97316,stroke-width:2px,color:#7c2d12
        classDef envStyle fill:#dcfce7,stroke:#22c55e,stroke-width:2px,color:#14532d
        classDef skipStyle fill:#f3f4f6,stroke:#9ca3af,stroke-width:2px,color:#374151

        class pkg decisionStyle
        class sdist,wheel,sdistwheel,editable,legacy,external pkgStyle
        class env_pkg,env_wheel,env_wheel2 envStyle
        class skip,no_env skipStyle

- ``sdist`` (default): builds a source distribution
- ``wheel``: builds a wheel (much faster to install)
- ``sdist-wheel``: builds a source distribution first, then builds a wheel from that sdist (validates sdist
  completeness)
- ``editable``: builds an editable wheel as defined by :PEP:`660`
- ``editable-legacy``: invokes pip with ``-e`` (fallback when the backend doesn't support PEP 660)
- ``skip``: skips packaging entirely (useful for tools like linters that don't need the project installed)
- ``external``: uses an externally provided package

Build environments
==================

tox uses a virtual environment for building, whose name depends on the artifact type:

- For source distributions: the :ref:`package_env` (default ``.pkg``)
- For wheels: the :ref:`wheel_build_env` (default ``.pkg-<impl><version>``, e.g. ``.pkg-cpython313``)
- For sdist-wheel: uses two environments — the :ref:`package_env` for building the sdist, and the :ref:`wheel_build_env`
  (default ``.pkg-<impl><version>``) for building the wheel from the extracted sdist

For pure Python projects (no C extensions), set :ref:`wheel_build_env` to the same value as :ref:`package_env`. This way
the wheel is built once and reused for all tox environments:

.. tab:: TOML

    .. code-block:: toml

         [env_run_base]
         package = "wheel"
         wheel_build_env = ".pkg"

.. tab:: INI (deprecated)

    .. code-block:: ini

         [testenv]
         package = wheel
         wheel_build_env = .pkg

Packaging environment configuration
===================================

Packaging environments do **not** inherit settings from ``env_run_base`` (TOML) or ``[testenv]`` (INI). Instead, they
inherit from the ``env_pkg_base`` table (TOML) or ``[pkgenv]`` section (INI). This prevents test settings from
conflicting with packaging settings.

.. tab:: TOML

    .. code-block:: toml

       [env_pkg_base]
       pass_env = ["PKG_CONFIG", "PKG_CONFIG_PATH"]

.. tab:: INI (deprecated)

    .. code-block:: ini

       [pkgenv]
       pass_env =
           PKG_CONFIG
           PKG_CONFIG_PATH

To configure a specific packaging environment, use the standard environment syntax (e.g. ``[testenv:.pkg]`` in INI or
``env.".pkg"`` in TOML).

.. _auto-provisioning:

*******************
 Auto-provisioning
*******************

When the installed tox version does not satisfy either the :ref:`requires` or the :ref:`min_version`, tox automatically
creates a virtual environment under :ref:`provision_tox_env` name that satisfies those constraints and delegates all
calls to this meta environment.

.. mermaid::

    flowchart TD
        invoke[tox invoked] --> check{requires and min_version satisfied?}
        check -- yes --> run[run normally]
        check -- no --> create[create .tox/.tox virtualenv]
        create --> install[install tox + required plugins]
        install --> delegate[re-invoke tox inside .tox/.tox]
        delegate --> run

        classDef decisionStyle fill:#fef9c3,stroke:#eab308,stroke-width:2px,color:#713f12
        classDef envStyle fill:#dcfce7,stroke:#22c55e,stroke-width:2px,color:#14532d
        classDef cmdStyle fill:#ede9fe,stroke:#8b5cf6,stroke-width:2px,color:#3b0764

        class check decisionStyle
        class create,install envStyle
        class invoke,run,delegate cmdStyle

For example given:

.. tab:: TOML

    .. code-block:: toml

         requires = ["tox>=4", "tox-uv>=1"]

.. tab:: INI (deprecated)

    .. code-block:: ini

         [tox]
         requires =
             tox>=4
             tox-uv>=1

tox will automatically ensure that both the minimum version and requires constraints are satisfied, by creating a
virtual environment under ``.tox``, and then installing into it ``tox>=4`` and ``tox-uv>=1``. Afterwards all tox
invocations are forwarded to the tox installed inside ``.tox/.tox`` (referred to as the provisioned tox).

This allows tox to automatically set up itself with all its plugins for the current project. If the host tox satisfies
the constraints no provisioning is done (to avoid setup cost and indirection).

.. note::

    The provisioning environment (``.tox`` by default) does **not** inherit settings from ``env_run_base`` (TOML) or
    ``[testenv]`` (INI). It must be explicitly configured if you need to customize it (e.g. ``env.".tox"`` in TOML or
    ``[testenv:.tox]`` in INI).

.. _parallel_mode:

***************
 Parallel mode
***************

tox allows running environments in parallel mode via the ``parallel`` sub-command:

- After the packaging phase completes tox runs environments in parallel processes (multi-thread based).
- The ``--parallel`` flag takes an argument specifying the degree of parallelization, defaulting to ``auto``:

  - ``all`` to run all invoked environments in parallel,
  - ``auto`` to limit it to the number of CPUs tox may run on, which respects the CPU affinity mask (``taskset``, a
    container's cpuset),
  - or pass an integer to set that limit.

- On Linux, use ``--cpus-per-worker N`` to give each active worker a separate group of ``N`` logical CPUs. Commands
  inherit the worker's CPU affinity. Without this option, all workers share the CPUs available to tox.

  For example, ``taskset -c 0-6 tox -p auto --cpus-per-worker 2`` runs at most three environments at once. The first
  three workers use CPUs 0-1, 2-3 and 4-5. CPU 6 stays unused because it cannot form a full group. As each environment
  finishes, its group becomes available to the next one. The same limit applies to ``-p all`` and larger numeric limits.
  A smaller numeric limit still applies. tox reports an error if it cannot form even one group.

- Parallel mode displays a progress spinner while running environments in parallel, and reports outcome as soon as
  environments complete. To run without the spinner, use ``--parallel-no-spinner``.
- Parallel mode by default shows output only of failed environments and ones marked as :ref:`parallel_show_output` ``=
  true``.
- Environments can declare dependencies on other environments via :ref:`depends`. tox re-orders the environment list to
  satisfy these dependencies (also for sequential runs). In parallel mode, tox only schedules an environment once all of
  its dependencies have finished (independent of their outcome).

  ``depends`` supports glob patterns (``*``, ``?``, ``[seq]``) using :py:mod:`fnmatch`, so instead of listing each
  environment explicitly you can write ``depends = 3.*`` to match all environments starting with ``3.``.

  .. warning::

      ``depends`` does not pull in dependencies into the run target. For example, if you select ``3.13,3.12,coverage``
      via ``-e`` tox will only run those three (even if ``coverage`` may specify as ``depends`` other targets too --
      such as ``3.13, 3.12, 3.11``).

- ``--parallel-live`` / ``-o`` shows live output of stdout and stderr, and turns off the spinner.
- Parallel evaluation disables standard input. Use non-parallel invocation if you need standard input.

Example final output:

.. code-block:: bash

    $ tox -e 3.13,3.12,coverage -p all
    3.12: OK ✔ in 9.53 seconds
    3.13: OK ✔ in 9.96 seconds
    coverage: OK ✔ in 2 seconds
    ___________________________ summary ______________________________________________________
      3.13: commands succeeded
      3.12: commands succeeded
      coverage: commands succeeded
      congratulations :)

Example progress bar, showing a rotating spinner, the number of environments running and their list (limited up to 120
characters):

.. code-block:: bash

    ⠹ [2] 3.13 | 3.12

****************
 Fail-fast mode
****************

When running multiple environments, tox normally runs all of them even if an early environment fails. The
``--fail-fast`` flag stops execution after the first environment failure, saving time in CI pipelines and development
workflows.

.. code-block:: bash

    tox run -e 3.13,3.12,3.11 --fail-fast

You can also enable it per-environment via the ``fail_fast`` configuration:

.. tab:: TOML

    .. code-block:: toml

       [env.critical]
       fail_fast = true
       commands = [["pytest", "tests/critical"]]

.. tab:: INI (deprecated)

    .. code-block:: ini

       [testenv:critical]
       fail_fast = true
       commands = pytest tests/critical

The fail-fast behavior:

- Works in both sequential and parallel execution modes.
- In parallel mode, environments already running when a failure occurs will continue to completion. Only environments
  not yet queued will be skipped.
- Respects :ref:`ignore_outcome` -- environments with ``ignore_outcome = true`` will not trigger fail-fast even if they
  fail.
- Respects environment dependencies defined via :ref:`depends` -- dependent environments will not run if a dependency
  fails with fail-fast enabled.
- Environments not yet started are skipped with exit code -2 and marked as ``SKIP`` in the output.
- Tox returns a failing environment's exit code unless tox itself encounters an error, such as a failed write to the
  ``--result-json`` file.

***************************
 Configuration inheritance
***************************

Every tox environment has its own configuration section. If a value is not defined in the environment-specific section,
it falls back to the base section (:ref:`base` configuration). For ``tox.toml`` this is the ``env_run_base`` table, for
``tox.ini`` this is ``[testenv]``. If the base section also lacks the value, the configuration default is used.

.. tab:: TOML

    .. code-block:: toml

         [env_run_base]
         commands = [["pytest", "tests"]]

         [env.test]
         description = "run the test suite with pytest"

.. tab:: INI (deprecated)

    .. code-block:: ini

         [testenv]
         commands = pytest tests

         [testenv:test]
         description = run the test suite with pytest

Here ``test`` inherits ``commands`` from the base because it is not specified in ``[env.test]``.

.. _virtualenv-version-pinning:

****************************
 Virtualenv version pinning
****************************

tox creates isolated environments using :pypi:`virtualenv`, which it imports as a library. This works well when the
installed virtualenv supports all target Python versions, but breaks down at the edges: older virtualenv releases
(pre-20.22) are required for Python 3.6 support, while the latest virtualenv is needed for Python 3.15+. Since tox can
only import one virtualenv version per process, projects that need both old and new Pythons in a single ``tox.toml`` hit
a wall.

tox closes this gap automatically: for each environment it checks the targeted :ref:`base_python` against the installed
virtualenv's `version support timeline <https://virtualenv.pypa.io/en/latest/reference/compatibility.html>`_, and when
that interpreter can no longer be created, it derives a :ref:`virtualenv_spec` pinning the newest virtualenv that still
can. To stay conservative it only downgrades when *every* ``base_python`` candidate is unsupported -- otherwise tox may
resolve to a creatable interpreter and no bootstrap is needed.

The :ref:`virtualenv_spec` setting (whether derived or set explicitly) resolves this by decoupling the virtualenv used
for environment creation from the one tox imports. When tox creates an environment with a non-empty spec, it:

1. Creates a bootstrap venv using the stdlib ``venv`` module.
2. Installs the specified virtualenv version into that bootstrap venv via pip.
3. Runs the bootstrapped virtualenv as a subprocess instead of calling ``session_via_cli()`` from the imported library.

The bootstrap is cached in ``.virtualenv-bootstrap/`` under :ref:`work_dir` and keyed by a hash of the spec string, so
different specs get separate environments. A file lock protects against concurrent bootstrap creation (relevant in
parallel mode). Subsequent runs reuse the bootstrap if its virtualenv version still matches and the module is present.
If the module has been removed, tox rebuilds the bootstrap before creating the environment.

Before reusing or creating a bootstrap, tox checks that the cache parent resolves within :ref:`work_dir`. A symlink or
Windows junction pointing outside it stops the bootstrap. If an individual entry resolves outside the cache, tox
rebuilds that entry before checking its virtualenv version.

On Windows, tox builds the bootstrap environment in a temporary directory under the work directory, then moves it into
the cache after installation. A junction substituted for the cache entry during setup cannot redirect ``venv`` writes.
The project work directory may itself be linked, within the limits :ref:`work_dir` describes.

When ``virtualenv_spec`` resolves to empty, tox uses the imported virtualenv with zero overhead -- the subprocess path
only activates for a non-empty spec. The spec is included in the environment cache key, so changing it (or a virtualenv
upgrade that changes the derived value) triggers automatic recreation.

This design mirrors tox's own auto-provisioning mechanism (``requires`` / ``min_version``), where tox bootstraps itself
into a separate environment when the running installation doesn't meet the declared requirements.

***********************
 Environment discovery
***********************

Editors need an interpreter path before they can offer completion, navigation or a debugger. tox keeps its environments
under ``.tox``, a directory editors have no reason to search, so for years the answer was to copy a path out of ``tox
devenv`` output and paste it into a settings dialog, then repeat it after every recreate.

:PEP:`832` standardizes where to look: a ``.venv`` at the project root is either the environment itself or a redirect
file holding the path of one. An editor that opens the project reads one line and knows its interpreter. A draft of the
PEP listed every environment of a project in a ``.python-envs`` file. It went back to a single redirect after workflow
tool authors warned that tools sharing one list would overwrite each other's entries and change the default under the
user.

tox runs many environments, and most exist to run tests, so the redirect names a deliberate choice: the environment in
:ref:`venv_redirect_env`, else one named ``dev``, else the first that installs the project in development mode. A
project that uses tox for tests and another tool for its development environment gets no redirect file. The pick depends
on the configuration rather than on which environments ran, and tox waits until that environment exists. ``tox devenv``
is an explicit request for a development environment, so it points the redirect at the one it creates, replacing any
redirect file, and later runs leave it in place.

The PEP asks tools not to overwrite a redirect file another tool wrote. The file carries no marker of who wrote it, so
tox judges by the target. It treats a path inside the :ref:`work_dir` or one of its environments as its own and leaves
any other path in place. It leaves a ``.venv`` directory alone, so projects managed by ``python -m venv``, uv or PDM
keep working as before. tox writes no redirect file either while a tox environment's :ref:`env_dir` is ``.venv`` and
:ref:`venv_redirect` is unset, because that environment is the ``.venv`` the PEP describes. Set :ref:`venv_redirect` to
``true`` there and tox stops the run. Before it builds that environment, tox deletes a redirect file an earlier tox run
left in its place, and fails the environment on any other file it finds there. And because an environment is unusable
between the moment tox empties it and the moment the new interpreter lands, tox removes its redirect before a recreate
and writes it back once the run ends.

The feature is provisional. :PEP:`832` is still a draft whose format changed twice during review, and tox tracks the PEP
rather than its own earlier behavior, so a minor or patch release may change what tox writes. Set :ref:`venv_redirect`
to ``false`` if you need a stable project root until the Steering Council accepts the PEP.

tox writes into the project root by default, because editors gain from a discovery convention when tools follow it
unprompted. Set :ref:`venv_redirect` to ``false`` if you would rather tox left the project root alone.

*******************
 Known limitations
*******************

Interactive terminal programs
=============================

Programs that require advanced terminal control — such as IPython, debuggers with rich UIs, or any tool built on
`prompt_toolkit <https://python-prompt-toolkit.readthedocs.io/>`__ — need direct terminal access to work correctly.

By default, tox captures subprocess output by routing ``stdout`` and ``stderr`` through pseudo-terminal (PTY) pairs.
This is necessary for logging, result reporting, and colorized output. However, the subprocess's ``stdin`` remains
connected to the real terminal. This means ``stdin`` and ``stdout`` are on *different* terminal devices.

Libraries like ``prompt_toolkit`` assume all streams share the same terminal. They set raw mode on ``stdin`` (to read
individual keystrokes) while writing VT100 escape sequences to ``stdout`` (for cursor positioning, screen clearing,
etc.). When ``stdout`` goes through tox's capture buffer instead of directly to the terminal, escape sequences are
delayed and the synchronous terminal control these libraries depend on breaks.

Solution:

Use the ``--no-capture`` (or ``-i``) flag to disable output capture and give the subprocess direct terminal access:

.. code-block:: bash

    # Run IPython with full terminal support
    tox run -e 3.13 -i -- ipython

    # Run debugger interactively
    tox run -e 3.13 -i -- python -m pdb script.py

This flag is mutually exclusive with ``--result-json`` and parallel mode. See :ref:`run-interactive-programs` for
details.

Alternative workarounds if you cannot use ``--no-capture``:

- For IPython, pass ``--simple-prompt`` to disable ``prompt_toolkit``'s advanced terminal features.
- For other tools, look for a "dumb terminal" or "no-color" mode that avoids VT100 escape sequences.

Debian/Ubuntu without ``python3-venv``
======================================

On Debian and Ubuntu, the system Python is split into multiple packages. The ``python3`` package does not include the
:mod:`venv` module or :mod:`ensurepip` — these are in the separate ``python3-venv`` package.

tox itself is **not affected** because it uses :pypi:`virtualenv` (which bundles its own bootstrap mechanism) rather
than stdlib :mod:`venv`. However, tools that tox *runs as commands* inside environments may use stdlib :mod:`venv`
internally and fail. A common example is :pypi:`build` (``pyproject-build``), which creates an isolated build
environment using :mod:`venv` when a recent ``pip`` is available.

If you see errors like:

.. code-block:: text

    The virtual environment was not created successfully because ensurepip is not available.
    On Debian/Ubuntu systems, you need to install the python3-venv package.

this is the tool inside the tox environment hitting the missing system package, not tox itself.

**Solutions:**

- Install the system venv package: ``apt install python3-venv`` (or ``python3.X-venv`` for a specific version).
- Use :pypi:`tox-uv`, which replaces both the environment creation and package installation with :pypi:`uv`, avoiding
  the stdlib :mod:`venv` dependency entirely.

Misplaced configuration keys
============================

tox configuration is split into two sections: **core** (``[tox]`` / top-level TOML) and **environment** (``[testenv]`` /
``env_run_base`` in TOML). Options placed in the wrong section are silently ignored because tox cannot distinguish a
misplaced option from a plugin-defined key that isn't loaded yet (e.g. during provisioning).

To detect misplaced keys:

- Run ``tox run -v`` — unused keys are printed as warnings before the final report.
- Run ``tox config`` — unused keys appear as ``# !!! unused:`` comments per section.
- Run ``tox config --format json`` or ``--format toml`` — unused keys appear in an ``"unused"`` array per section.

For example, putting ``ignore_base_python_conflict`` in ``[testenv]`` instead of ``[tox]``:

.. tab:: INI (deprecated)

    .. code-block:: text

        [testenv:py]
        ...
        # !!! unused: ignore_base_python_conflict

.. tab:: JSON

    .. code-block:: json

        {
          "env": {
            "py": {
              "unused": ["ignore_base_python_conflict"]
            }
          }
        }

.. tab:: TOML

    .. code-block:: toml

        [env.py]
        unused = ["ignore_base_python_conflict"]

See the :ref:`Core <conf-core>` and :ref:`tox environment <conf-testenv>` reference sections for which options belong
where.

******************
 Related projects
******************

tox has influenced several other projects in the Python test automation space. If tox doesn't quite fit your needs or
you want to do more research, we recommend taking a look at these projects:

- `nox <https://nox.thea.codes/en/stable/>`__ is a project similar in spirit to tox but different in approach. The
  primary key difference is that it uses Python scripts instead of a configuration file. It might be useful if you find
  tox configuration too limiting but aren't looking to move to something as general-purpose as ``Invoke`` or ``make``.
- `Invoke <https://www.pyinvoke.org/>`__ is a general-purpose task execution library, similar to Make. Invoke is far
  more general-purpose than tox but it does not contain the Python testing-specific features that tox specializes in.
