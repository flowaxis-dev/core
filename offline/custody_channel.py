"""One authenticated exchange per private pipe. No key, backup or admin messages."""
import hmac
import json
import re
import secrets

from offline import transfer


def _tag(key, role, *fields):
    if not isinstance(key, bytes) or len(key) != 32:
        raise ValueError("dedicated 32-byte channel key required")
    frame = json.dumps(["flowaxis-custody-v1", role, *fields], separators=(",", ":")).encode()
    return hmac.digest(key, frame, "sha384").hex()


def _verify(tag, key, role, *fields):
    if not isinstance(tag, str) or not hmac.compare_digest(tag, _tag(key, role, *fields)):
        raise ValueError("custody authentication failed")


def _read(reader):
    line = reader.readline(4096)
    if not line.endswith("\n"):
        raise ValueError("missing or oversized custody frame")
    return json.loads(line)


def _write(writer, *fields):
    print(json.dumps(fields, separators=(",", ":")), file=writer, flush=True)


def _hex(value, length):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{%d}" % length, value):
        raise ValueError("invalid custody frame")
    return value


def serve(reader, writer, key, path, identity, *, binding=None, checkpoint=None):
    """Handle exactly one request with a fresh challenge and pinned local identity."""
    client, = _read(reader)
    context = (identity, _hex(client, 64), secrets.token_hex(32))
    if binding is not None:
        context += (_hex(binding, 96),)
    _write(writer, context[2], _tag(key, "hello", context))
    expected, request, tag = _read(reader)
    _verify(tag, key, "request", context, expected, request)
    if not isinstance(request, list) or len(request) not in (5, 6) or request[1] != identity:
        raise ValueError("foreign custody request")
    if binding is not None and expected != checkpoint:
        raise ValueError("wrong retained checkpoint")
    reply, pin = transfer.exchange(path, *request, expected=_hex(expected, 96))
    _write(writer, reply, pin, _tag(key, "reply", context, tag, reply, pin))


def call(reader, writer, key, expected, *request, binding=None):
    """Return a verified response and the checkpoint to retain before acknowledging."""
    client = secrets.token_hex(32)
    _write(writer, client)
    server, hello = _read(reader)
    context = (request[1], client, _hex(server, 64))
    if binding is not None:
        context += (_hex(binding, 96),)
    _verify(hello, key, "hello", context)
    tag = _tag(key, "request", context, _hex(expected, 96), request)
    _write(writer, expected, request, tag)
    reply, pin, signature = _read(reader)
    _verify(signature, key, "reply", context, tag, reply, pin)
    if request[0] == "nonce":
        _hex(reply, 64)
    elif reply != list(request):
        raise ValueError("wrong custody acknowledgement")
    else:
        reply = tuple(reply)
    return reply, _hex(pin, 96)
