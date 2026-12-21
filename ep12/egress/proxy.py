"""Episode 12: the egress allow-list. The only way out of the service's network.

A client sends `CONNECT host:port`. If host:port is on the list the proxy opens the tunnel; if not, it answers 403 and
writes one line. It does not look inside the tunnel (the traffic is TLS), so it decides by the name the client sent.
Plain standard library, no key."""
import os
import select
import socket
import socketserver
import sys
import threading
import time

ALLOW = [x.strip().lower() for x in os.environ.get("EGRESS_ALLOW", "api.deepseek.com:443").split(",") if x.strip()]
PORT = int(os.environ.get("EGRESS_PORT", "3128"))


def allowed(target):
    return target.strip().lower() in ALLOW


def log(line):
    print(time.strftime("%H:%M:%S ") + line, flush=True)


class Handler(socketserver.StreamRequestHandler):
    timeout = 30

    def deny(self, why):
        self.wfile.write(("HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n").encode())
        log("DENY %s (%s)" % (self.target, why))

    def handle(self):
        self.target = "?"
        try:
            first = self.rfile.readline(2048).decode("latin-1").split()
            while True:                                   # read the headers, ignore them
                line = self.rfile.readline(2048)
                if line in (b"\r\n", b"\n", b""):
                    break
        except OSError:
            return
        if len(first) < 2 or first[0] != "CONNECT":
            return self.deny("only CONNECT")
        self.target = first[1]
        if not allowed(self.target):
            return self.deny("not on the list")
        host, _, port = self.target.rpartition(":")
        try:
            upstream = socket.create_connection((host, int(port)), timeout=10)
        except (OSError, ValueError):
            self.wfile.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            return log("FAIL %s" % self.target)
        self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        self.wfile.flush()
        log("ALLOW %s" % self.target)
        pair = [self.connection, upstream]
        try:
            while True:
                ready, _, _ = select.select(pair, [], [], 60)
                if not ready:
                    break
                for s in ready:
                    data = s.recv(65536)
                    if not data:
                        return
                    (upstream if s is self.connection else self.connection).sendall(data)
        except OSError:
            pass
        finally:
            upstream.close()


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128


if __name__ == "__main__":
    log("egress allow-list: %s" % ", ".join(ALLOW))
    Server(("0.0.0.0", PORT), Handler).serve_forever()
