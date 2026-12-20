Keep commas that belong to a single entry when a list setting is written on one line. For example,
``requires = requests[security,socks], myplugin>=1,<2`` now loads as two requirements, and a glob character class
such as ``pass_env = FOO_[A,B]`` stays one pattern.
