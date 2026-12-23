"""Run from the repository root with python -m unittest discover -s tests."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import hashlib
import json
import ssl
import threading
import unittest
from unittest.mock import patch

from tools import speaker


class ClientTests(unittest.TestCase):
    def test_command_bounds(self):
        for value in ("volume=0", "volume=100", "brightness=5", "doubao", "local", "agent", "stop", "confirm"):
            self.assertTrue(speaker.valid_command(value))
        for value in ("brightness=4", "volume=-1", "volume=101", "tone\n", "volume=1.0", "erase"):
            self.assertFalse(speaker.valid_command(value))

    def test_image_type(self):
        image = bytearray(4096)
        image[0] = 0xe9
        image[12] = 9
        image[32:36] = bytes.fromhex("3254cdab")
        image[80:90] = b"ai_speaker"
        speaker.check_image(image)
        for i in [0, 12, 32, 80]:
            wrong = image.copy()
            wrong[i] ^= 1
            with self.assertRaises(ValueError):
                speaker.check_image(wrong)
        with self.assertRaises(ValueError):
            speaker.check_image(image[:128])

    def test_tls_and_upload(self):
        received = []

        class MockBoard(BaseHTTPRequestHandler):
            def handle(self):
                try:
                    super().handle()
                except (BrokenPipeError, ConnectionResetError):
                    # A pin mismatch closes the connection before HTTP starts.
                    if getattr(self, "requestline", ""):
                        raise

            def log_message(self, *args):
                pass

            def do_GET(self):
                received.append((self.path, self.headers, self.rfile.read(int(self.headers.get("Content-Length", 0)))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"state":"Idle"}')

            do_POST = do_GET

        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(speaker.LOCAL / "device.crt", speaker.LOCAL / "device.key")
        with HTTPServer(("127.0.0.1", 0), MockBoard) as srv:
            srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            try:
                dev = speaker.Speaker("127.0.0.1")
                with patch.object(speaker.http.client.HTTPSConnection, "default_port", srv.server_port):
                    self.assertEqual(json.loads(dev.request("status"))["state"], "Idle")
                    dev.request("control", b"tone")
                    self.assertEqual(received[1][2], b"tone")
                    self.assertTrue(received[0][1]["Authorization"] == "Bearer " + dev.token)
                    image = (speaker.ROOT / "build/ai_speaker.bin").read_bytes()
                    dev.request("ota", image)
                    path, headers, body = received[-1]
                    self.assertEqual(path, "/api/ota")
                    self.assertEqual(headers["X-SHA256"], hashlib.sha256(image).hexdigest())
                    self.assertTrue(image == body)
                    dev.cert = b"wrong cert"
                    with self.assertRaisesRegex(ValueError, "Wrong device"):
                        dev.request("status")
                    self.assertEqual(len(received), 3)
            finally:
                srv.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
