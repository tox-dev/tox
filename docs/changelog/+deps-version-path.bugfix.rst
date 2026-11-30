Refuse a dependency version that makes pip install a local directory or archive, such as ``setuptools=={env:VERSION}``
with ``VERSION`` set to ``=x/../build`` or ``1.0+x.zip``, instead of passing it to pip.
