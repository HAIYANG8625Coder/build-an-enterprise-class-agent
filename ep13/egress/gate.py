"""Episode 12: the front door. A network with no way out cannot publish a port to the host (tested on Colima, 21 Dec),
so this container sits on both networks and passes bytes between the host's port and the service. Nothing else."""
import os
import select
import socket
import socketserver

TARGET = (os.environ.get("GATE_TARGET_HOST", "agentd"), int(os.environ.get("GATE_TARGET_PORT", "8700")))


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            back = socket.create_connection(TARGET, timeout=10)
        except OSError:
            return
        pair = [self.request, back]
        try:
            while True:
                ready, _, _ = select.select(pair, [], [], 600)
                if not ready:
                    return
                for s in ready:
                    data = s.recv(65536)
                    if not data:
                        return
                    (back if s is self.request else self.request).sendall(data)
        except OSError:
            pass
        finally:
            back.close()


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128


if __name__ == "__main__":
    Server(("0.0.0.0", int(os.environ.get("GATE_PORT", "8700"))), Handler).serve_forever()
