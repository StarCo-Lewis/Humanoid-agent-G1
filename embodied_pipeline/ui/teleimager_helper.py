"""Fixed TeleImager single-shot helper, run by the workstation's camera Python.

    <camera python> -I teleimager_helper.py <scripts dir> <host> <port> <out.jpg>

It imports the workstation's own ``camera_stream`` module, reads five frames from the
head camera, calls ``decode_jpeg`` on the last one as documented (its return value has no
contract, so only an exception counts as failure) and writes only that JPEG to the given
path. The console then verifies the full JPEG itself with Pillow. One JSON line on stdout
reports the outcome. No shell, no secrets; this file never imports the console and the
console never imports ``camera_stream``.
"""
import json
import os
import sys

FRAMES = 5
POLL_MS = 3000
STREAM_ARG = 5  # Third argument of head_camera_stream as given by the workstation team.


def emit(**fields):
    print(json.dumps(fields, ensure_ascii=False), flush=True)


def main(argv):
    scripts, host, port, out = argv
    sys.path.insert(0, scripts)
    try:
        from camera_stream import head_camera_stream, decode_jpeg
    except ImportError as exc:
        emit(ok=False, kind="missing_dependency", message=str(exc))
        return 3
    try:
        jpeg = None
        with head_camera_stream(host, int(port), STREAM_ARG) as (stream, _port):
            for _ in range(FRAMES):
                if not stream.poll(POLL_MS):
                    raise TimeoutError("no frame within {} ms".format(POLL_MS))
                jpeg = stream.recv()
        if not isinstance(jpeg, (bytes, bytearray)) or not jpeg:
            raise ValueError("camera returned no JPEG bytes")
        decode_jpeg(jpeg)
    except ImportError as exc:
        emit(ok=False, kind="missing_dependency", message=str(exc))
        return 3
    except TimeoutError as exc:
        emit(ok=False, kind="timeout", message=str(exc))
        return 2
    except Exception as exc:  # Report, never retry.
        emit(ok=False, kind=type(exc).__name__, message=str(exc))
        return 2
    part = out + ".part"
    with open(part, "wb") as handle:
        handle.write(bytes(jpeg))
    os.replace(part, out)
    emit(ok=True, frames_read=FRAMES, bytes=len(jpeg))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
