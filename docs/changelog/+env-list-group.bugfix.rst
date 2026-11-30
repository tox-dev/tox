Refuse an entry separator that a substitution adds between braces tox keeps as text in an INI list, set, dictionary or
:ref:`env_list` entry. A value inside a factor group such as ``unit-{sqlite,{env:BACKEND}}`` can no longer close the
group and select another environment, and a value inside a JSON ``config_settings`` row can no longer add a setting. A
substitution that is a whole member of a factor group can still expand to several members.
