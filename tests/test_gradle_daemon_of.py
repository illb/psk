import socket
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hooks"))
import gradle_lock_stall as stall  # noqa: E402

SERVER = ("import socket,sys\ns=socket.create_server(('127.0.0.1',0))\n"
          "print(s.getsockname()[1],flush=True)\nc,_=s.accept()\nprint('ok',flush=True)\nc.recv(1)\n")


class DaemonOfTest(unittest.TestCase):
    def test_finds_the_listener_behind_a_loopback_connection(self):
        server = subprocess.Popen([sys.executable, "-c", SERVER], stdout=subprocess.PIPE, text=True)
        self.addCleanup(server.stdout.close)
        self.addCleanup(server.wait)
        port = int(server.stdout.readline())
        client = subprocess.Popen(
            [sys.executable, "-c",
             f"import socket,sys\nc=socket.create_connection(('127.0.0.1',{port}))\nsys.stdin.read()"],
            stdin=subprocess.PIPE)
        self.addCleanup(client.wait)
        self.addCleanup(client.stdin.close)
        self.assertEqual(server.stdout.readline().strip(), "ok")
        self.assertEqual(stall.daemon_of(client.pid), server.pid)


if __name__ == "__main__":
    unittest.main()
