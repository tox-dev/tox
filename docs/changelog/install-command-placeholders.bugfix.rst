Keep literal arguments in ``install_command`` when their values spell ``{opts}`` or ``{packages}``.
Installer plugins can use ``Pip.install_slot(command, "{opts}")`` to find the placeholder and skip literal arguments.
