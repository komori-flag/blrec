import logging
import os
import re
import sys
from datetime import datetime
from typing import TYPE_CHECKING, Optional, Union

from loguru import logger
from tqdm import tqdm

from .typing import LOG_LEVEL

if TYPE_CHECKING:
    from loguru import Record

__all__ = 'configure_logger', 'TqdmOutputStream', 'InterceptHandler'

LOGURU_CONSOLE_FORMAT = (
    '<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | '
    '<level>{level}</level> | '
    '<cyan>{module}</cyan>:<cyan>{line}</cyan> | '
    '<level>{extra[room_id]}</level> - '
    '<level>{message}</level>'
)

LOGURU_FILE_FORMAT = (
    '<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | '
    '<level>{level}</level> | '
    '<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | '
    '<level>{extra[room_id]}</level> - '
    '<level>{message}</level>'
)

# bilibili-api names its live danmaku loggers "LiveDanmaku_{room_id}".
_ROOM_ID_IN_LOGGER_NAME = re.compile(r'LiveDanmaku_(\d+)')


class TqdmOutputStream:
    def write(self, string: str = '') -> None:
        tqdm.write(string, file=sys.stderr, end='')

    def isatty(self) -> bool:
        return sys.stderr.isatty()


class InterceptHandler(logging.Handler):
    """Redirect stdlib logging records to loguru.

    Third-party packages (bilibili-api, urllib3, websockets, uvicorn...) use
    the stdlib logging module, whose output would otherwise bypass blrec's
    loguru sinks (console + log file) and ignore the log level setting.
    """

    def emit(self, record: logging.LogRecord) -> None:
        # The same record may reach several intercept handlers through the
        # logger hierarchy when a package both attaches a handler and lets
        # the record propagate; forward it only once.
        if getattr(record, '_blrec_intercepted', False):
            return
        record._blrec_intercepted = True  # type: ignore[attr-defined]

        try:
            level: Union[str, int] = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        module = os.path.splitext(os.path.basename(record.pathname))[0]
        # Keep the room id shown by blrec's formats for loggers created per
        # room, e.g. bilibili-api's "LiveDanmaku_545100".
        match = _ROOM_ID_IN_LOGGER_NAME.search(record.name)

        def patcher(record_: 'Record') -> None:
            extra = record_['extra']
            if match is not None:
                extra['room_id'] = int(match.group(1))
            record_.update(
                name=record.name,
                module=module,
                function=record.funcName,
                line=record.lineno,
            )

        logger.patch(patcher).opt(exception=record.exc_info).log(
            level, record.getMessage()
        )


_console_handler_id: Optional[int] = None
_file_handler_id: Optional[int] = None

_old_log_dir: Optional[str] = None
_old_console_log_level: Optional[LOG_LEVEL] = None
_old_backup_count: Optional[int] = None

_stdlib_logging_intercepted = False


def _intercept_stdlib_logging() -> None:
    global _stdlib_logging_intercepted

    # The root level only gates loggers that don't set their own level, so
    # packages such as bilibili-api that call setLevel(INFO) still log.
    logging.basicConfig(handlers=[InterceptHandler()], level=logging.INFO, force=True)

    if _stdlib_logging_intercepted:
        return
    _stdlib_logging_intercepted = True

    # Drop the handlers installed by third-party packages before the
    # interception, and let their records propagate to the root handler.
    for stdlib_logger in logging.root.manager.loggerDict.values():
        if isinstance(stdlib_logger, logging.Logger):
            stdlib_logger.handlers.clear()
            stdlib_logger.propagate = True

    # Some packages (e.g. bilibili-api) add their own StreamHandler when
    # their logger is created later; replace it so that the output goes
    # through loguru instead of writing to stderr and ignoring the level
    # configured in blrec.
    original_add_handler = logging.Logger.addHandler

    def add_handler(self: logging.Logger, hdlr: logging.Handler) -> None:
        if not isinstance(hdlr, (InterceptHandler, logging.NullHandler)):
            hdlr = InterceptHandler()
        original_add_handler(self, hdlr)

    logging.Logger.addHandler = add_handler  # type: ignore[method-assign]


def configure_logger(
    log_dir: str,
    *,
    console_log_level: LOG_LEVEL = 'INFO',
    backup_count: Optional[int] = None,
) -> None:
    global _console_handler_id, _file_handler_id
    global _old_log_dir, _old_console_log_level, _old_backup_count

    logger.configure(extra={'room_id': ''})

    _intercept_stdlib_logging()

    if console_log_level != _old_console_log_level:
        if _console_handler_id is not None:
            logger.remove(_console_handler_id)
        else:
            logger.remove()  # remove the default stderr handler

        if bool(os.environ.get('BLREC_PROGRESS')):
            _console_handler_id = logger.add(
                TqdmOutputStream(),
                level=console_log_level,
                format=LOGURU_CONSOLE_FORMAT,
            )
        else:
            _console_handler_id = logger.add(
                sys.stderr, level=console_log_level, format=LOGURU_CONSOLE_FORMAT
            )

        _old_console_log_level = console_log_level

    if log_dir != _old_log_dir or backup_count != _old_backup_count:
        log_file_path = make_log_file_path(log_dir)
        logger.info(f'log file: {log_file_path}')

        file_handler_id = logger.add(
            log_file_path,
            level='TRACE' if bool(os.environ.get('BLREC_TRACE')) else 'DEBUG',
            format=LOGURU_FILE_FORMAT,
            enqueue=True,
            rotation="00:00",
            retention=backup_count,
            backtrace=True,
            diagnose=True,
        )

        if _file_handler_id is not None:
            logger.remove(_file_handler_id)

        _file_handler_id = file_handler_id

        _old_log_dir = log_dir
        _old_backup_count = backup_count


def make_log_file_path(log_dir: str) -> str:
    data_time_string = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
    filename = f'blrec_{data_time_string}.log'
    return os.path.abspath(os.path.join(log_dir, filename))
