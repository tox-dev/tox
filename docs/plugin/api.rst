######################
 Plugin API reference
######################

*************
 tox objects
*************

register
========

.. automodule:: tox.tox_env.register
    :members:
    :exclude-members: REGISTER

.. autodata:: REGISTER
    :no-value:

config
======

.. autoclass:: tox.config.cli.parser.ArgumentParserWithEnvAndConfig
    :members:

.. autoclass:: tox.config.cli.parser.ToxParser
    :members:

.. autoclass:: tox.config.cli.parser.Parsed
    :members:

.. autoclass:: tox.config.cli.parse.Options

.. autoclass:: tox.config.main.Config
    :members:
    :exclude-members: __init__, make

.. autoclass:: tox.config.loader.section.Section
    :members:

.. autoclass:: tox.config.loader.api.ConfigLoadArgs
    :members:

.. autoclass:: tox.config.sets.ConfigSet
    :members:
    :special-members: __iter__, __contains__

.. autoclass:: tox.config.sets.CoreConfigSet
    :members:

.. autoclass:: tox.config.sets.EnvConfigSet
    :members:

.. autoclass:: tox.config.of_type.ConfigDefinition
    :members:

.. autoclass:: tox.config.of_type.ConfigDynamicDefinition
    :members:

.. autoclass:: tox.config.of_type.ConfigConstantDefinition
    :members:

.. autoclass:: tox.config.source.api.Source
    :members:

.. autoclass:: tox.config.source.api.FactorLabelSource
    :members:

.. autoclass:: tox.config.loader.api.Override
    :members:

.. autoclass:: tox.config.set_env.SetEnvReference

.. autoclass:: tox.config.set_env.SetEnvEntry

.. autoclass:: tox.config.set_env.SetEnv
    :members:

.. autoclass:: tox.config.set_env.SetEnvLines

.. autoclass:: tox.config.set_env.Replacer

.. autoclass:: tox.config.loader.replacer.MatchExpression
    :members:

.. autoclass:: tox.config.loader.replacer.MatchError

.. autoclass:: tox.config.loader.replacer.LoadedText

.. autoclass:: tox.config.loader.api.Loader
    :members:

.. autoclass:: tox.config.loader.memory.MemoryLoader
    :members:

.. autoclass:: tox.config.loader.convert.Convert
    :members:

.. autoclass:: tox.config.types.EnvList
    :members:
    :special-members: __bool__, __iter__

.. autoclass:: tox.config.types.Command
    :members:

.. autoclass:: tox.config.types.FactorGroup
    :members:

.. autoclass:: tox.config.loader.convert.Factory
    :members:

environments
============

.. autoclass:: tox.tox_env.api.ToxEnv
    :members:

.. autoclass:: tox.tox_env.api.ToxEnvCreateArgs

.. autoclass:: tox.tox_env.errors.Fail

.. autoclass:: tox.tox_env.runner.RunToxEnv
    :members:

.. autoclass:: tox.tox_env.package.PackageToxEnv
    :members:

.. autoclass:: tox.tox_env.package.Package
    :members:

journal
=======

.. autoclass:: tox.journal.env.EnvJournal
    :members:
    :exclude-members: __init__
    :special-members: __bool__, __setitem__

report
======

.. py:currentmodule:: logging

.. py:attribute:: Handler.name
    :no-index-entry:

    A standard handler stores its name for lookup. Tox reports the active environment name instead and ignores
    assignments to this attribute.

.. py:currentmodule:: tox.report

.. autoclass:: tox.report.ToxHandler
    :members:
    :exclude-members: stream, format, patch_thread, write_out_err, suspend_out_err

.. autoclass:: tox.report.HandledError

execute
=======

.. autoclass:: tox.execute.request.ExecuteRequest
    :members:

.. autoclass:: tox.execute.request.StdinSource
    :members:

.. autoclass:: tox.execute.api.Outcome
    :members:

.. autoclass:: tox.execute.api.ExecuteOptions
    :members:

.. autoclass:: tox.execute.api.Execute
    :members:

.. autoclass:: tox.execute.api.ExecuteStatus
    :members:

.. autoclass:: tox.execute.api.FinishedExecuteStatus
    :members:

.. autoclass:: tox.execute.api.ExecuteInstance
    :members:

.. autoclass:: tox.execute.stream.SyncWrite
    :members:

installer
=========

.. autodata:: tox.tox_env.installer.InstallArguments

.. autoclass:: tox.tox_env.python.pip.req.file.EnvironmentProvider

.. autoclass:: tox.tox_env.python.pip.req.file.RequirementsFile

.. autoclass:: tox.tox_env.python.pip.req_file.PythonDeps
    :no-show-inheritance:

.. autoclass:: tox.tox_env.python.pylock.Pylock

.. autoclass:: tox.tox_env.installer.Installer
    :members:

session
=======

.. autoclass:: tox.session.state.State
    :members:

.. autoclass:: tox.session.env_select.CliEnv
    :members:

.. autoclass:: tox.session.env_select.EnvSelector
    :members:

.. autoclass:: tox.tox_env.info.Info
    :members:

testing
=======

.. automodule:: tox.pytest
    :no-members:

.. autoclass:: tox.pytest.ToxProject
    :members:

.. autoclass:: tox.pytest.ToxProjectCreator
    :members:

.. autoclass:: tox.pytest.ToxRunOutcome
    :members:
