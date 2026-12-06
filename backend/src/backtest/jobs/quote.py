import threading
from collections.abc import Callable
from concurrent.futures import Future

from backtest.data.errors import DataError


class QuoteRequests:
    """Let the worker stop waiting for a blocking Futu REST request."""

    def __init__(self) -> None:
        self._completed = threading.Event()
        self._completed.set()

    def call[T](
        self, operation: Callable[[threading.Event], T], check: Callable[[], None]
    ) -> T:
        check()
        if not self._completed.is_set():
            # An abandoned request may still be waiting on the HTTP socket.
            # Keep worker quote requests serialized to avoid piling up calls.
            raise DataError("DATA_SOURCE_UNAVAILABLE", "上一条富途请求尚未结束。")
        completed = self._completed
        completed.clear()
        abandoned = threading.Event()
        result: Future[T] = Future()

        def run() -> None:
            try:
                result.set_result(operation(abandoned))
            except Exception as error:
                result.set_exception(error)
            finally:
                completed.set()

        try:
            threading.Thread(target=run, daemon=True).start()
        except RuntimeError:
            completed.set()
            raise
        try:
            while not completed.wait(0.2):
                check()
            check()
            return result.result()
        finally:
            abandoned.set()
