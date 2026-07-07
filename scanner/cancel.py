"""Cooperative cancellation for long pipeline runs.

A CancelToken is threaded through the pipeline; stages check it between steps,
and any live `claude -p` subprocess registers itself so Abort kills it
immediately (token burn stops mid-call, not at the next stage boundary).
"""
import subprocess
import threading


class ScanAborted(Exception):
    """The user hit Abort. Handlers must re-raise, never swallow."""


class CancelToken:
    def __init__(self):
        self._event = threading.Event()
        self._procs: set = set()
        self._lock = threading.Lock()

    def cancel(self):
        self._event.set()
        with self._lock:
            procs = list(self._procs)
        for p in procs:
            try:
                p.kill()
            except OSError:
                pass

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def check(self):
        if self._event.is_set():
            raise ScanAborted

    def register(self, proc):
        with self._lock:
            self._procs.add(proc)
        if self._event.is_set():  # cancel raced the launch — kill straight away
            try:
                proc.kill()
            except OSError:
                pass

    def unregister(self, proc):
        with self._lock:
            self._procs.discard(proc)


def run_proc(cmd: list[str], input_text: str, timeout: int,
             cancel: CancelToken | None = None) -> tuple[int, str, str]:
    """subprocess.run(capture_output=True, text=True) equivalent whose live
    process is registered with the cancel token. Returns (returncode, stdout,
    stderr); raises ScanAborted if the process died because of an abort."""
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    if cancel:
        cancel.register(proc)
    try:
        stdout, stderr = proc.communicate(input_text, timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise
    finally:
        if cancel:
            cancel.unregister(proc)
    if cancel:
        cancel.check()  # abort killed it → ScanAborted, not a confusing exit-code error
    return proc.returncode, stdout, stderr
