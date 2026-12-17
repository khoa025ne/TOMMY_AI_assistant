"""Storage interlock for Linux server runtime and the offline restore helper."""
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def server_storage_guard(path: Path) -> Iterator[None]:
    # Docker production is Linux. Windows standalone does not use this helper.
    if sys.platform != "linux":
        raise RuntimeError("Server storage restore interlock requires Linux")
    import fcntl

    path.mkdir(parents=True, exist_ok=True)
    fd = os.open(path / ".tommy-storage.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o660)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        if (path / ".tommy-restore-journal").exists() or any(path.glob(".restore_staging_*")):
            raise RuntimeError("Unresolved restore transaction; recover storage before startup")
        yield
    finally:
        os.close(fd)
