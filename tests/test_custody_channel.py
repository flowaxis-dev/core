from concurrent.futures import ThreadPoolExecutor
from hashlib import sha384
from io import StringIO
import json
from pathlib import Path
import secrets
import socket
import tempfile
import unittest
from unittest.mock import patch

from offline import custody_channel as channel, transfer


class CustodianTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "source"
        self.other = self.path.with_name("replacement")
        self.identity = transfer.provision(self.path)
        self.key = secrets.token_bytes(32)
        self.start = transfer.snapshot(self.path, self.identity)
        self.pin = sha384(self.start).hexdigest()
        self.request = ("prepare", self.identity, 1, None, "a"*96, "b"*64)

    def send(self, *request):
        def server(sock):
            with sock, sock.makefile("r") as reader, sock.makefile("w") as writer:
                channel.serve(reader, writer, self.key, self.path, self.identity)

        with ThreadPoolExecutor(1) as pool:
            client, peer = socket.socketpair()
            client.settimeout(5)
            peer.settimeout(5)
            worker = pool.submit(server, peer)
            with client, client.makefile("r") as reader, client.makefile("w") as writer:
                reply, self.pin = channel.call(reader, writer, self.key, self.pin, *request)
            worker.result()
            return reply

    def test_restore_pending_then_continue_over_authenticated_pipe(self):
        self.assertEqual(self.send(*self.request), self.request)
        pending = transfer.snapshot(self.path, self.identity)
        self.assertEqual(self.pin, sha384(pending).hexdigest())
        transfer.restore(self.other, self.identity, pending, expected=self.pin)
        self.path = self.other
        self.assertEqual(self.send("nonce", self.identity, 1, None, None), "b"*64)
        self.send("reserved", *self.request[1:5])
        self.send("confirm", *self.request[1:5])
        self.send("check", *self.request[1:5])
        self.assertNotEqual(self.pin, sha384(pending).hexdigest())
        self.assertRaises(ValueError, transfer.restore, self.other.with_suffix(".old"),
                          self.identity, pending, expected=self.pin)

    def test_changed_foreign_old_or_occupied_backup(self):
        self.send(*self.request)
        data = transfer.snapshot(self.path, self.identity)
        for bad in (data+b" ", self.start, data.replace(b"b"*64, b"c"*64)):
            self.assertRaises(ValueError, transfer.restore, self.other, self.identity, bad, expected=self.pin)
        self.assertRaises(ValueError, transfer.restore, self.other, "0"*64, data, expected=self.pin)
        self.assertFalse(self.other.exists())
        self.assertRaises(FileExistsError, transfer.restore, self.path, self.identity, data, expected=self.pin)
        self.assertEqual(data, transfer.snapshot(self.path, self.identity))

    def test_live_rollback_blocks_writes_even_with_matching_identity(self):
        transfer.restore(self.other, self.identity, self.start, expected=self.pin)
        self.send(*self.request)
        with self.assertRaisesRegex(ValueError, "stale"):
            transfer.exchange(self.other, *self.request, expected=self.pin)
        self.assertEqual(transfer.snapshot(self.other, self.identity), self.start)

    def test_tampered_or_replayed_request_cannot_write(self):
        client, server = "c"*64, "d"*64
        context = (self.identity, client, server)
        tag = channel._tag(self.key, "request", context, self.pin, self.request)
        for salt, key, request in ((server, self.key, (*self.request[:-1], "f"*64)),
                                   ("e"*64, self.key, self.request),
                                   (server, secrets.token_bytes(32), self.request)):
            frame = json.dumps([client])+"\n"+json.dumps([self.pin, request, tag])+"\n"
            with patch.object(channel.secrets, "token_hex", return_value=salt):
                self.assertRaises(ValueError, channel.serve, StringIO(frame), StringIO(), key,
                                  self.path, self.identity)
        self.assertEqual(transfer.snapshot(self.path, self.identity), self.start)

    def test_wrong_peer_stale_hello_and_bad_reply(self):
        server = "a"*64
        context = (self.identity, "b"*64, server)
        hello = json.dumps([server, channel._tag(self.key, "hello", context)])+"\n"
        for salt, key in (("c"*64, self.key), ("b"*64, secrets.token_bytes(32))):
            out = StringIO()
            with patch.object(channel.secrets, "token_hex", return_value=salt):
                self.assertRaises(ValueError, channel.call, StringIO(hello), out, key, self.pin, *self.request)
            self.assertEqual(len(out.getvalue().splitlines()), 1)
        tag = channel._tag(self.key, "request", context, self.pin, self.request)
        mac = channel._tag(self.key, "reply", context, tag, self.request, self.pin)
        with patch.object(channel.secrets, "token_hex", return_value=context[1]):
            for response in ("", "x"*4096, json.dumps([self.request, "0"*96, mac])+"\n"):
                self.assertRaises(ValueError, channel.call, StringIO(hello+response), StringIO(),
                                  self.key, self.pin, *self.request)

    def test_lost_authenticated_replies_retry_only_the_exact_last_append(self):
        before = self.pin
        self.send(*self.request)
        pending = self.pin
        self.pin = before
        self.send(*self.request)
        self.assertEqual(self.pin, pending)
        self.assertRaises(ValueError, transfer.exchange, self.path, *self.request[:-1],
                          "e"*64, expected=before)
        confirm = ("confirm", *self.request[1:5])
        self.assertRaises(ValueError, transfer.exchange, self.path, *confirm, expected=before)
        self.send(*confirm)
        confirmed = self.pin
        self.pin = pending
        self.send(*confirm)
        self.assertEqual(confirmed, self.pin)
        self.assertRaises(ValueError, transfer.exchange, self.path, *confirm, expected=before)
        self.assertRaises(ValueError, transfer.exchange, self.path, *self.request, expected=pending)

    def test_invalid_log_rejected_even_with_matching_file_digest(self):
        for events, nonces in (([[2, "a"*96]], []),
                               ([[1, "a"*96], [2, "b"*96]], []),
                               ([], [[1, "b"*64]])):
            data = json.dumps(["flowaxis-custodian-v1", self.identity, events, nonces],
                              separators=(",", ":")).encode()
            self.assertRaises(ValueError, transfer.restore, self.other, self.identity, data,
                              expected=sha384(data).hexdigest())
            self.assertFalse(self.other.exists())
