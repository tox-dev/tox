Accept a marker right after the URL of a dependency, as in ``demo @ https://example.com/demo-1.0.zip; python_version >=
"3.10"``. tox 4.67.18 and later rejected this form, which pip installs, unless a space came before the semicolon. A
marker written without any space is no longer taken for a part of the URL.
