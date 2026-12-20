Reject a negative or NaN ``suicide_timeout``, ``interrupt_timeout`` or ``terminate_timeout`` when the configuration
loads. A NaN timeout waited for the process to exit on its own, so tox never escalated to the next signal.
