from queue import Full, Queue
from threading import Thread, current_thread
from typing import Any, Callable, Dict, Optional, TypeVar

from loguru import logger
from reactivex import Observable, abc
from reactivex.disposable import CompositeDisposable, Disposable, SerialDisposable

_T = TypeVar('_T')

_STOP = object()


def observe_on_new_thread(
    queue_size: Optional[int] = None,
    thread_name: Optional[str] = None,
    logger_context: Optional[Dict[str, Any]] = None,
) -> Callable[[Observable[_T]], Observable[_T]]:
    def observe_on(source: Observable[_T]) -> Observable[_T]:
        def subscribe(
            observer: abc.ObserverBase[_T],
            scheduler: Optional[abc.SchedulerBase] = None,
        ) -> abc.DisposableBase:
            disposed = False
            subscription = SerialDisposable()
            queue: Queue[Any] = Queue(maxsize=queue_size or 0)

            def run() -> None:
                with logger.contextualize(**(logger_context or {})):
                    while not disposed:
                        item = queue.get()
                        if item is _STOP:
                            return
                        item()

            thread = Thread(target=run, name=thread_name, daemon=True)
            thread.start()

            def enqueue(item: Any) -> None:
                # Do not block forever when the queue is full: the consumer
                # thread exits on disposal and would never drain the queue.
                while not disposed:
                    try:
                        queue.put(item, timeout=0.5)
                    except Full:
                        continue
                    else:
                        return

            def deliver_terminal(callback: Callable[[], None]) -> None:
                # The downstream completion/error handler may synchronously
                # stop the recorder, which disposes this operator and joins
                # the consumer thread. Deliver the notification on a separate
                # thread so that the consumer thread can exit.
                Thread(
                    target=callback,
                    name=f'{thread_name or "ObserveOn"}::Terminal',
                    daemon=True,
                ).start()

            def on_next(value: _T) -> None:
                enqueue(lambda: observer.on_next(value))

            def on_error(exc: Exception) -> None:
                enqueue(lambda: deliver_terminal(lambda: observer.on_error(exc)))

            def on_completed() -> None:
                enqueue(lambda: deliver_terminal(observer.on_completed))

            def dispose() -> None:
                nonlocal disposed
                disposed = True
                try:
                    queue.put_nowait(_STOP)
                except Full:
                    pass
                if thread is not current_thread():
                    thread.join()

            subscription.disposable = source.subscribe(
                on_next, on_error, on_completed, scheduler=scheduler
            )

            return CompositeDisposable(subscription, Disposable(dispose))

        return Observable(subscribe)

    return observe_on
