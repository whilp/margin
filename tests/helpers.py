"""Small helpers the tests share. Importing it points Margin's data
(MARGIN_DATA: log.db and the rest) at a fresh folder, never the real one."""
import os
import tempfile
import time

os.environ["MARGIN_DATA"] = DATA = tempfile.mkdtemp(prefix="margin-data-")


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def alive(pid):
    """PID runs (a zombie waiting for init to reap it doesn't)."""
    for _ in range(20):
        try:
            with open(f"/proc/{pid}/stat") as f:
                if f.read().rsplit(")", 1)[1].split()[0] == "Z":
                    return False
        except OSError:
            return False
        time.sleep(0.05)
    return True
