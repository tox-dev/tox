``--force-dep`` no longer overwrites the value of an option in ``deps`` that matches the forced project name, such as
``--only-binary helper`` or ``--trusted-host helper``. The option lost its value and pip never received the forced
requirement, so neither setting took effect.
