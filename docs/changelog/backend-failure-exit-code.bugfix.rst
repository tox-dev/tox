A packaging backend failure that carries no non-zero exit code now fails its environment with exit code 1 instead of
passing the run.
