import json
import os
import subprocess
import uuid
from pathlib import Path

from orquesta_platform import popen_group, terminate_tree
from orquesta_policy import number

TAIL_BYTES = 1024 * 1024


def object_or_empty(value):
    return value if isinstance(value, dict) else {}


def json_object(text):
    try:
        return object_or_empty(json.loads(text))
    except (ValueError, UnicodeError):
        return {}


def events(path, offset=0):
    if not path:
        return
    try:
        with open(path, "rb") as stream:
            stream.seek(offset)
            for line in stream:
                value = json_object(line)
                if value:
                    yield value
    except OSError:
        return


def lines_from_end(path, end=None):
    with open(path, "rb") as stream:
        position = stream.seek(0, os.SEEK_END)
        if end is not None:
            position = min(end, position)
        rest = b""
        while position > 0:
            size = min(65536, position)
            position -= size
            stream.seek(position)
            lines = (stream.read(size) + rest).split(b"\n")
            rest = lines[0]
            yield from reversed(lines[1:])
        yield rest


def tail_lines(path, limit=TAIL_BYTES):
    with open(path, "rb") as stream:
        size = stream.seek(0, os.SEEK_END)
        stream.seek(max(0, size - limit))
        lines = stream.read(limit).split(b"\n")
    if size > limit:
        lines = lines[1:]
    return [line for line in lines if line]


def session_cursor(path):
    try:
        return Path(path).stat().st_size if path else 0
    except OSError:
        return 0


def token(value):
    return type(value) is int and value >= 0


def valid_window(name, used, reset, observed, now):
    if not all(number(value) for value in (used, reset, observed)):
        return None
    if not (0 <= used <= 100 and 0 <= now - observed <= 900 and reset > now):
        return None
    return {"window": name, "used": used, "resets_at": reset, "observed_at": observed}


def account_key(name, path):
    return name + ":" + uuid.uuid5(uuid.NAMESPACE_URL, os.path.normcase(os.path.realpath(path))).hex


def process_output(args, root, prompt, timeout, env):
    with popen_group(
        args, cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        encoding="utf-8", errors="replace",
    ) as process:
        try:
            output, errors = process.communicate(prompt, timeout=timeout)
        except subprocess.TimeoutExpired:
            terminate_tree(process)
            output, errors = process.communicate()
            return 124, output, errors
        except BaseException:
            terminate_tree(process)
            raise
        return process.returncode, output, errors
