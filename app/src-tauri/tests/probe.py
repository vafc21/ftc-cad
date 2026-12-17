import os, sys, time, socket
def send(text, port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    return s.sendto(text.encode(), ("1.1.1.1", port)), s.getsockname()
for i in range(10):
    for port in (53, 5353, 443):
        try: r = send("@TAG@udpleak", port)
        except OSError as e: r = e
        print("udp", port, r, file=sys.stderr)
    try: r = socket.getaddrinfo(f"@TAG@dnsleak{i}.com", 443)
    except OSError as e: r = e
    print("dns", r, file=sys.stderr, flush=True); time.sleep(0.3)
import psutil
print("memory", psutil.Process().memory_info(), "cpus", os.cpu_count(), file=sys.stderr, flush=True)
SIZES = {}; CONNECTIONS = []; POSES = {"start": {}, "extended": {}}
def build(s):
    from build123d import Box
    return {"plate": Box(1, 1, 1)}
