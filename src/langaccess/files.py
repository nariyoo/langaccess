# -*- coding: utf-8 -*-
"""Atomic replacement of a finished file.

`ingest` and `retry` write the new file beside the old one and move it across with `os.replace`, so
an interruption cannot leave a partial file at the path a later stage reads as a run.

On Windows the replace fails with PermissionError (WinError 5) while another process, such as a
virus scanner or a search indexer, holds the destination open. The move is therefore retried for
about a second, and if it still fails the error names the finished file and what renaming it does.
"""
import os
import time

REPLACE_TRIES = 6
REPLACE_PAUSE = 0.2


class ReplaceBlocked(OSError):
    """A finished file that could not be moved into place, with the path it is waiting at."""

    def __init__(self, message, finished, target):
        OSError.__init__(self, message)
        self.finished = finished
        self.target = target


def replace_atomically(tmp, target, tries=REPLACE_TRIES, pause=REPLACE_PAUSE):
    """Move `tmp` onto `target`, waiting out whatever else is holding the destination.

    Returns `target`. Raises `ReplaceBlocked` naming the finished file, which is still complete on
    disk.
    """
    last = None
    for attempt in range(tries):
        try:
            os.replace(tmp, target)
            return target
        except PermissionError as e:
            # Windows only: the destination is open in another process. Any other failure (missing
            # source, cross-device path) is a caller fault and is raised.
            last = e
            if attempt + 1 < tries:
                time.sleep(pause)
    raise ReplaceBlocked(
        '%s could not be replaced, because something else on this machine is holding it open (%s). '
        'Nothing was lost: the finished file is %s, and renaming that over %s completes the write.'
        % (target, last, tmp, target), tmp, target)
