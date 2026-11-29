"""One worker thread. The Tk thread drains results only while some are waiting.

Uses a plain daemon thread + Queue instead of concurrent.futures so the process
never imports concurrent.futures or logging (~3.9 MB saved).
"""

import threading
from queue import Empty, Queue

from deskwidgets import log, winapi

_STOP = object()


class Worker:
    def __init__(self, schedule):
        self._schedule = schedule
        self._jobs = Queue()
        self._queue = Queue()
        self._lock = threading.Lock()
        self._draining = False
        self._stopped = False
        self._thread = None

    def submit(self, fn, done):
        with self._lock:
            if self._stopped:
                return
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="desk-worker", daemon=True)
                self._thread.start()
        self._jobs.put((fn, done))

    def post(self, done):
        """Hand a Tk-thread callback across from another thread."""
        self._enqueue(done, None, None)

    def drain(self):
        try:
            while True:
                with self._lock:
                    try:
                        done, value, error = self._queue.get_nowait()
                    except Empty:
                        self._draining = False
                        return
                # One failing callback must not stop the queue: _draining would stay
                # True and no later result, tray command, or theme switch would run.
                try:
                    done(value, error)
                except Exception as exc:
                    log.record(log.error_kind(exc))
        except BaseException:
            # KeyboardInterrupt/SystemExit: let it through, but let the next item restart draining.
            with self._lock:
                self._draining = False
            raise

    def shutdown(self):
        with self._lock:
            self._stopped = True
            started = self._thread is not None
        if started:
            self._jobs.put(_STOP)

    def join(self, timeout):
        """Wait up to timeout seconds for jobs queued before shutdown() to finish."""
        with self._lock:
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def _run(self):
        winapi.set_thread_eco_qos()
        while True:
            job = self._jobs.get()
            if job is _STOP:
                return
            fn, done = job
            try:
                value = fn()
                error = None
            except Exception as exc:
                value = None
                error = type(exc).__name__
                log.record(log.error_kind(exc))
            try:
                self._enqueue(done, value, error)
            except Exception as exc:
                # Keep the worker alive: a lost result is better than every later job lost.
                log.record(log.error_kind(exc))

    def _enqueue(self, done, value, error):
        with self._lock:
            if self._stopped:
                # Exiting: the Tk thread may be blocked in join(). Handing it a result would
                # block this thread too and stop the remaining queued writes.
                return
            self._queue.put((done, value, error))
            start = not self._draining
            self._draining = True
        if start:
            try:
                self._schedule(0, self.drain)
            except Exception:
                # Never leave _draining stuck True: later results would never be delivered.
                with self._lock:
                    self._draining = False
                raise
