Mask the password of a URL in command displays, command logs and ``--result-json`` when the user name or password holds
an unencoded ``/``, ``?``, ``#`` or whitespace, such as ``http://CORP/jane:secret@proxy``; such passwords were shown in
clear.
