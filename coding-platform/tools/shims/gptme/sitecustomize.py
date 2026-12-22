"""Loaded only when the platform launches gptme (PYTHONPATH points here; see tools/agents.py).

gptme 0.39.0 flushes its conversation log with os.fsync() on a file it opened read-only ("rb"). Windows refuses
fsync on a read-only handle with EBADF, so every run ends in "[Errno 9] Bad file descriptor" after the reply.
The data were already written and closed by then, so on Windows that one error is ignored; any other fsync
error is raised as usual. Remove this once a gptme release opens the file for writing before fsync.
"""
import errno, os

if os.name == "nt":
    _fsync = os.fsync

    def fsync(fd):
        try:
            return _fsync(fd)
        except OSError as e:
            if e.errno == errno.EBADF:
                return None
            raise

    os.fsync = fsync
