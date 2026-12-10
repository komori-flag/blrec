import os
import re
from datetime import datetime
from typing import Tuple

from blrec.bili.live import Live
from blrec.path import escape_path
from blrec.utils.mixins import AsyncCooperationMixin

__all__ = ('PathProvider',)


class PathProvider(AsyncCooperationMixin):
    def __init__(self, live: Live, out_dir: str, path_template: str) -> None:
        super().__init__()
        self._live = live
        self.out_dir = out_dir
        self.path_template = path_template

    def __call__(self, timestamp: int = None) -> Tuple[str, int]:
        if timestamp is None:
            timestamp = self._call_coroutine(self._live.get_timestamp())
        path = self._make_path(timestamp)
        return path, timestamp

    def _make_path(self, timestamp: int) -> str:
        date_time = datetime.fromtimestamp(timestamp)
        relpath = self.path_template.format(
            roomid=self._live.room_id,
            uname=escape_path(self._live.user_info.name),
            title=escape_path(self._live.room_info.title),
            area=escape_path(self._live.room_info.area_name),
            parent_area=escape_path(self._live.room_info.parent_area_name),
            year=date_time.year,
            month=str(date_time.month).rjust(2, '0'),
            day=str(date_time.day).rjust(2, '0'),
            hour=str(date_time.hour).rjust(2, '0'),
            minute=str(date_time.minute).rjust(2, '0'),
            second=str(date_time.second).rjust(2, '0'),
        )

        pathname = os.path.abspath(
            os.path.expanduser(os.path.join(self.out_dir, relpath) + '.flv')
        )
        os.makedirs(os.path.dirname(pathname), exist_ok=True)
        root, ext = os.path.splitext(pathname)
        while self._path_conflicts(root):
            m = re.search(r'_\((\d+)\)$', root)
            if m is None:
                root += '_(1)'
            else:
                root = re.sub(r'\(\d+\)$', f'({int(m.group(1)) + 1})', root)
        pathname = root + ext

        return pathname

    @staticmethod
    def _path_conflicts(root: str) -> bool:
        """Check files sharing the stem, not just the recording extension.

        The hls recorder writes .m4s/.m3u8, and the postprocessor may leave
        .mp4, .xml, .jsonl etc. with the same stem. The returned extension is
        just a placeholder.
        """
        directory, stem = os.path.split(root)
        stem = os.path.normcase(stem)
        with os.scandir(directory) as entries:
            for entry in entries:
                name = os.path.normcase(entry.name)
                if name == stem or name.startswith(stem + '.'):
                    return True
        return False
