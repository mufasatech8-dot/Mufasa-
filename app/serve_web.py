"""Static server for the PWA shell.

Plain http.server lets browsers keep styles/scripts in the memory cache, so an
updated UI keeps loading the previous build. Every response here is marked
no-store so a reload always picks up the latest files.
"""
import os
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "www")


class NoCacheHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8788
    handler = partial(NoCacheHandler, directory=ROOT)
    server = ThreadingHTTPServer(("0.0.0.0", port), handler)
    print(f"serving {ROOT} on 0.0.0.0:{port} (no-store)", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
