When tox refused to empty a work directory that other accounts could change, because it held an entry owned by such an
account, it still made the directory private, so the next run used the environments inside it. A refused or interrupted
cleanup now closes the directory to other accounts but keeps its write bits until it is empty, so later runs refuse
again or finish emptying it. Delete the work directory if tox 4.67.11 to 4.67.17 reported ``tox will not remove it`` for
it.
