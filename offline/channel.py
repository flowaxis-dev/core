"""Single-client pipe to a supervisor-authenticated witness. No storage or admin API."""
from base64 import b64encode
from contextlib import contextmanager
from dataclasses import asdict
import json


class Channel:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer

    @contextmanager
    def observe(self, ticket, public, *, signature, register=False, claim=None, local=None):
        request = dict(ticket=asdict(ticket), public=public, signature=b64encode(signature).decode(),
                       register=register, claim=claim, local=local)
        print(json.dumps(request), file=self.writer, flush=True)
        if self.reader.readline(32) != "accepted\n":
            raise ValueError("witness denied or unavailable")
        yield
