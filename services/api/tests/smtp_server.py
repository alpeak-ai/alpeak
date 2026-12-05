"""A small local SMTP server for tests that send real email (app.mail)."""

from __future__ import annotations

import socketserver
import threading
from email import message_from_bytes
from email.policy import default as email_policy


class SmtpServer:
    """Just enough SMTP (RFC 5321) to receive mail: no TLS, no auth."""

    def __init__(self) -> None:
        self.messages: list = []
        self.refuse = False
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                self.wfile.write(b"220 test ESMTP\r\n")
                while line := self.rfile.readline():
                    cmd = line.decode().strip().upper()
                    if cmd.startswith(("EHLO", "HELO")):
                        self.wfile.write(b"250 test\r\n")
                    elif cmd.startswith("MAIL FROM"):
                        self.wfile.write(b"550 refused\r\n" if outer.refuse else b"250 ok\r\n")
                    elif cmd.startswith("RCPT TO"):
                        self.wfile.write(b"250 ok\r\n")
                    elif cmd == "DATA":
                        self.wfile.write(b"354 go\r\n")
                        data = b""
                        while (chunk := self.rfile.readline()) != b".\r\n":
                            data += chunk[1:] if chunk.startswith(b"..") else chunk
                        outer.messages.append(message_from_bytes(data, policy=email_policy))
                        self.wfile.write(b"250 queued\r\n")
                    elif cmd == "QUIT":
                        self.wfile.write(b"221 bye\r\n")
                        return
                    else:
                        self.wfile.write(b"250 ok\r\n")

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


HASH_KEY = "k" * 32


def smtp_env(smtp: SmtpServer, **over: str) -> dict[str, str]:
    """Settings that point the app's email at `smtp`."""
    return {"SMTP_HOST": "127.0.0.1", "SMTP_PORT": str(smtp.port), "SMTP_SECURITY": "none",
            "MAIL_FROM": "Alpeak <hello@alpeak.test>", "PUBLIC_URL": "https://app.alpeak.test",
            "ACCOUNT_HASH_KEY": HASH_KEY, **over}
