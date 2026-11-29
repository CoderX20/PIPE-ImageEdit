"""Release unreferenced staged blocks when a transaction fails."""

from contextlib import contextmanager


@contextmanager
def stage(store):
    pending = set()
    try:
        yield pending
    except BaseException:
        store.discard(pending)
        raise
