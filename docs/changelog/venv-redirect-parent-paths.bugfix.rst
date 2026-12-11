Write an absolute path in the :PEP:`832` ``.venv`` redirect when ``..`` leads outside the project, and recognize the
redirect on later runs. For example, ``tox devenv ../venv`` now records the full path to the sibling environment.
