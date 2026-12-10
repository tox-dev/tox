Apply a generative INI section such as ``[testenv:{.tox,unit}]`` to the provision environment, and to an environment a
core setting refers to with ``{[tox:<env>]<key>}``; tox used to configure these with ``[testenv]`` alone.
