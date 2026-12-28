"""The downloads that root makes (download.py), from a real curl and a web server on this computer."""
import http.server
import os
import threading

import pytest

from ftccad_server import download as download_module
from ftccad_server.download import NotDownloaded, download

MB = 2**20


@pytest.fixture
def web(monkeypatch):
    """web(answers): the address of a server that gives one after the other. Each is (status, chunks to send, whether
    the answer ends as it should); the last one is given again and again. `web.sent` counts the bytes."""
    monkeypatch.setattr(download_module, "PAUSES_S", (0, 0))
    servers = []

    def start(*answers):
        left = list(answers)

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                start.asked += 1
                status, chunks, whole = left.pop(0) if len(left) > 1 else left[0]
                self.send_response(status)
                self.send_header("Transfer-Encoding", "chunked")   # so it never says how long it is
                self.end_headers()
                try:
                    for chunk in chunks:
                        self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                        start.sent += len(chunk)
                    if whole:
                        self.wfile.write(b"0\r\n\r\n")
                except OSError:
                    pass
                self.close_connection = True

            def log_message(self, *args):
                pass

        servers.append(http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        threading.Thread(target=servers[-1].serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{servers[-1].server_port}/file"

    start.sent = start.asked = 0
    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture
def old_curl(tmp_path, monkeypatch):
    """Ubuntu 22.04's curl 7.81 keeps no limit if the size is not told first ("before curl 8.4.0, when the file size is
    not known prior to download, for such files this option has no effect"): here the option is simply left away."""
    curl = tmp_path / "bin" / "curl"
    curl.parent.mkdir()
    curl.write_text("""#!/bin/bash
args=()
while [ $# -gt 0 ]; do if [ "$1" = --max-filesize ]; then shift 2; else args+=("$1"); shift; fi; done
PATH=${PATH#*:} exec curl "${args[@]}"
""")
    curl.chmod(0o755)
    monkeypatch.setenv("PATH", f"{curl.parent}:{os.environ['PATH']}")


def test_a_file_comes_whole(web, tmp_path):
    parts = [os.urandom(MB), b"x" * 3 * MB, b"end"]
    file = download(web((200, parts, True)), tmp_path / "file", "It", biggest=4 * MB + 3)   # just as big as it may be
    assert file.read_bytes() == b"".join(parts)


def test_the_size_limit_is_kept_while_the_data_comes_whatever_curl_does(web, tmp_path, old_curl):
    with pytest.raises(NotDownloaded) as error:
        download(web((200, [b"x" * MB] * 200, True)), tmp_path / "file", "The page of BenchCAD", biggest=2 * MB)
    assert str(error.value) == "The page of BenchCAD is over the 2 MB that it may have, so it was not taken"
    assert web.asked == 1 and web.sent < 30 * MB and not (tmp_path / "file").exists()   # what was on its way still counts


def test_what_passes_is_tried_again_from_the_beginning(web, tmp_path):
    url = web((503, [b"later"], True), (200, [b"half of "], False), (200, [b"half of ", b"it"], True))
    assert download(url, tmp_path / "file", "It").read_bytes() == b"half of it" and web.asked == 3


def test_after_three_tries_it_says_so_and_leaves_nothing(web, tmp_path):
    with pytest.raises(NotDownloaded, match=r"^It could not be downloaded \(curl: 22\)$"):
        download(web((500, [b"no"], True)), tmp_path / "file", "It")
    assert web.asked == 3 and not (tmp_path / "file").exists()
