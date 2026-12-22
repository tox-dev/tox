######################
 Plugin How-to Guides
######################

***********************
 Plugin hook lifecycle
***********************

The diagram below shows when each plugin hook fires during a tox run:

.. mermaid::

    flowchart TD
        start(( )) --> first_options[installed plugins: tox_add_option]
        first_options --> register[tox_register_tox_env]
        register --> add_option[all plugins: tox_add_option]
        add_option --> extend[tox_extend_envs]
        extend --> core_config[tox_add_core_config]
        core_config --> env_config[tox_add_env_config]

        env_config --> envloop

        subgraph envloop [for each environment]
            direction TB
            on_install[tox_on_install]
            on_install --> before[tox_before_run_commands]
            before --> cmds[run commands]
            cmds --> after[tox_after_run_commands]
            after --> teardown[tox_env_teardown]
        end

        teardown --> done(( ))

        classDef setupStyle fill:#dbeafe,stroke:#3b82f6,stroke-width:2px,color:#1e3a5f
        classDef envStyle fill:#dcfce7,stroke:#22c55e,stroke-width:2px,color:#14532d
        classDef cmdStyle fill:#ede9fe,stroke:#8b5cf6,stroke-width:2px,color:#3b0764
        classDef installStyle fill:#ffedd5,stroke:#f97316,stroke-width:2px,color:#7c2d12

        class first_options,register,add_option,extend,core_config,env_config setupStyle
        class before,after,teardown envStyle
        class cmds cmdStyle
        class on_install installStyle

*************************************
 Add custom config to an environment
*************************************

Use :func:`tox_add_env_config <tox.plugin.spec.tox_add_env_config>` to register new configuration keys on every tox
environment. Users can then set these keys in ``tox.toml`` or ``tox.ini`` like any built-in setting.

.. code-block:: python

    from tox.config.sets import EnvConfigSet
    from tox.plugin import impl
    from tox.session.state import State


    @impl
    def tox_add_env_config(env_conf: EnvConfigSet, state: State) -> None:
        env_conf.add_config(
            keys=["my_timeout"],
            of_type=int,
            default=30,
            desc="timeout in seconds for custom checks",
        )

Access the value later via ``env_conf["my_timeout"]``.

In TOML, use numbers for numeric settings, including entries in lists and tables. If a plugin specifies
``of_type=Literal[1, 2]``, use ``1`` or ``2``. Neither ``true`` nor ``1.0`` matches the integer ``1``.

***********************************
 Run code before or after commands
***********************************

Use :func:`tox_before_run_commands <tox.plugin.spec.tox_before_run_commands>` and :func:`tox_after_run_commands
<tox.plugin.spec.tox_after_run_commands>` to execute logic around the ``commands`` phase. The ``tox_after_run_commands``
hook receives the exit code and the list of :class:`~tox.execute.api.Outcome` objects for each command.

.. code-block:: python

    import logging
    import time

    from tox.execute import Outcome
    from tox.plugin import impl
    from tox.tox_env.api import ToxEnv

    _start: float = 0


    @impl
    def tox_before_run_commands(tox_env: ToxEnv) -> None:
        global _start  # noqa: PLW0603
        _start = time.monotonic()


    @impl
    def tox_after_run_commands(
        tox_env: ToxEnv, exit_code: int, outcomes: list[Outcome]
    ) -> None:
        elapsed = time.monotonic() - _start
        # shown by default, tox prefixes the line with the environment name
        logging.warning("commands finished in %.1fs (exit code %d)", elapsed, exit_code)

*********************************
 Intercept package installations
*********************************

Use :func:`tox_on_install <tox.plugin.spec.tox_on_install>` to run logic whenever tox installs packages (deps, the
project itself, etc.). The ``section`` and ``of_type`` parameters identify which install phase triggered the call.

.. code-block:: python

    from typing import Any

    from tox.plugin import impl
    from tox.tox_env.api import ToxEnv


    @impl
    def tox_on_install(tox_env: ToxEnv, arguments: Any, section: str, of_type: str) -> None:
        print(f"Installing [{section}] {of_type}: {arguments}")  # noqa: T201

*******************************
 Clean up after an environment
*******************************

Use :func:`tox_env_teardown <tox.plugin.spec.tox_env_teardown>` to run cleanup logic after an environment finishes,
regardless of whether commands succeeded or failed.

.. code-block:: python

    from tox.plugin import impl
    from tox.tox_env.api import ToxEnv


    @impl
    def tox_env_teardown(tox_env: ToxEnv) -> None:
        cache_dir = tox_env.env_dir / ".cache"
        if cache_dir.exists():
            import shutil

            shutil.rmtree(cache_dir)

**************************************
 Register a custom environment runner
**************************************

Use :func:`tox_register_tox_env <tox.plugin.spec.tox_register_tox_env>` to register a custom run or package environment
type. This is the hook used by plugins like ``tox-uv`` to replace the default virtualenv-based runner.

.. code-block:: python

    from tox.plugin import impl
    from tox.tox_env.python.virtual_env.runner import VirtualEnvRunner
    from tox.tox_env.register import ToxEnvRegister


    class MyRunner(VirtualEnvRunner):
        @staticmethod
        def id() -> str:
            return "my-runner"

        # override methods to customize behavior


    @impl
    def tox_register_tox_env(register: ToxEnvRegister) -> None:
        register.add_run_env(MyRunner)

Set ``runner = my-runner`` in a tox environment to use it.

***********************************
 Package a plugin for distribution
***********************************

While ``toxfile.py`` works for project-local plugins, distributable plugins are standard Python packages that declare
the ``tox`` entry point.

In ``pyproject.toml``:

.. code-block:: toml

    [project]
    name = "tox-myplugin"
    version = "1.0.0"
    dependencies = ["tox>=4"]

    [project.entry-points.tox]
    myplugin = "tox_myplugin"

In ``src/tox_myplugin/__init__.py``, define your hooks exactly as in ``toxfile.py``:

.. code-block:: python

    def tox_append_version_info() -> str:
        return "myplugin-1.0.0"

After ``pip install tox-myplugin``, tox discovers the plugin automatically via the entry point.

*****************
 Testing plugins
*****************

tox ships a pytest plugin at :mod:`tox.pytest` with fixtures for spinning up isolated tox projects, faking package
indexes, and capturing output. To use it, declare a dependency on the ``testing`` extra so that ``pytest``,
``pytest-mock`` and ``devpi-process`` are pulled in:

.. code-block:: toml

    [dependency-groups]
    test = [
      "tox[testing]",
    ]

Then register the plugin in your ``conftest.py``:

.. code-block:: python

    pytest_plugins = "tox.pytest"

*********
 Logging
*********

tox uses Python's standard :mod:`logging` module. Plugin authors can use it to emit messages that integrate with tox's
output. The root logger is configured by tox at startup, so any ``logging`` call from plugin code is automatically
handled.

Getting a logger
================

Use :func:`logging.getLogger` with your plugin's package name:

.. code-block:: python

    import logging

    logger = logging.getLogger(__name__)

You can also call module-level functions like ``logging.info(...)`` directly, but using a named logger makes it easier
for users to filter output.

Verbosity levels
================

tox maps its ``-v`` / ``-q`` flags to standard logging levels:

.. list-table::
    :header-rows: 1
    :widths: 15 25 60

    - - Flags
      - Logging level
      - Notes
    - - ``-qq``
      - ``CRITICAL``
      - Almost nothing is shown.
    - - ``-q`` (quiet)
      - ``ERROR``
      - Only errors are shown.
    - - *(default)*
      - ``WARNING``
      - Warnings and above are shown. This is the first level that appears in normal output.
    - - ``-v``
      - ``INFO``
      - Informational messages appear.
    - - ``-vv``
      - ``DEBUG``
      - Debug messages appear, along with timestamps and source file locations.

.. tip::

    For messages that should be visible during normal usage (a plain ``tox run``), use ``logging.warning()``. Use
    ``logging.info()`` for detail that is only useful when diagnosing issues; it appears with ``-v``.

Coloring
========

tox applies color automatically based on the log level (when color output is enabled):

- **ERROR** and above: red
- **WARNING**: cyan
- **INFO** and below: white

There is a special convention for the ``WARNING`` level: if the message format string is ``"%s%s> %s"`` the first two
arguments keep the warning color, the ``>`` separator is dimmed, and the third argument is printed without color. This
is the pattern tox itself uses to echo each command it runs, such as ``commands[0]> pytest``:

.. code-block:: python

    # "my-plugin" keeps the warning color, the ">" is dimmed and the message is printed without color
    logging.warning("%s%s> %s", "", "my-plugin", "This is a warning message")

For other levels (including ``ERROR``), the entire line is colored, so inline formatting is not possible.

.. note::

    Color is controlled by the ``--colored`` flag and the ``NO_COLOR`` / ``FORCE_COLOR`` environment variables. Plugin
    code does not need to handle color escapes manually.

Debug output
============

At ``-vv`` (``DEBUG`` level), tox adds extra metadata to every log line:

- elapsed time in milliseconds
- one-letter level indicator (``D``, ``I``, ``W``, ``E``, ``C``)
- source file and line number

This is useful for profiling and tracing plugin behavior.

Complete example
================

.. code-block:: python

    import logging

    from tox.plugin import impl
    from tox.tox_env.api import ToxEnv

    logger = logging.getLogger(__name__)


    @impl
    def tox_before_run_commands(tox_env: ToxEnv) -> None:
        # Visible at -v or higher
        logger.info("preparing environment %s", tox_env.name)
        # Visible by default, the plugin name is followed by a dimmed ">"
        logger.warning(
            "%s%s> %s", "", __package__, f"running pre-checks for {tox_env.name}"
        )

******************
 Extension points
******************

.. automodule:: tox.plugin
    :members:
    :exclude-members: impl

.. autodata:: tox.plugin.marker.impl
    :no-value:

.. automodule:: tox.plugin.spec
    :members:

**************************************************
 Adopting a plugin under the tox-dev organization
**************************************************

You're free to host your plugin on your favorite platform. However, the core tox development happens on GitHub under the
``tox-dev`` organization. We are happy to adopt tox plugins under the ``tox-dev`` organization if:

- the plugin solves a valid use case and is not malicious,
- it's released on PyPI with at least 100 downloads per month (to ensure it's actively used).

What's in it for you:

- you get owner rights on the repository under the tox-dev organization,
- exposure of your plugin under the core umbrella,
- backup maintainers from other tox plugin developers.

How to apply:

- create an issue under the ``tox-dev/tox`` GitHub repository with the title :gh:`Adopt plugin \<name\>
  <login?return_to=https%3A%2F%2Fgithub.com%2Ftox-dev%2Ftox%2Fissues%2Fnew%3Flabels%3Dfeature%253Anew%26template%3Dfeature_request.md%26title%3DAdopt%2520plugin%26body%3D>`,
- wait for the green light by one of the maintainers (see :ref:`current-maintainers`),
- follow the `guidance by GitHub
  <https://docs.github.com/en/repositories/creating-and-managing-repositories/transferring-a-repository>`_,
- (optionally) add at least one other person as co-maintainer on PyPI.
