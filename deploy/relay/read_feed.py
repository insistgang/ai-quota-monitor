"""SSH forced command for the unprivileged feed user. Accepts no client input."""
import socket
import sys

with socket.socket(socket.AF_UNIX) as stream:
    stream.settimeout(70)
    stream.connect("/run/ai-quota-feed.sock")
    with stream.makefile("rb") as reader:
        data = reader.read(128 * 1024 + 1)
    if not data or len(data) > 128 * 1024:
        raise SystemExit(1)
    sys.stdout.buffer.write(data)
