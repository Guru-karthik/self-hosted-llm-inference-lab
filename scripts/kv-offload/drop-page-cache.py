#!/usr/bin/env python3
"""Drop the disk-tier files from the Linux page cache without root: sync, then posix_fadvise(DONTNEED) on every
file in the folder (works on clean pages of files we may open for reading). Used between turn 1 and the resumed
turns so that A4 reads from the disk and not from RAM. Prints how many files and bytes it touched."""
import json
import os
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[2]
folder = Path(sys.argv[1] if len(sys.argv) > 1 else json.load(open(root / "results/kv-offload/preflight.json"))["disk_choice"]["KV_DISK_MOUNT"])
os.sync()
count = size = 0
for path in folder.iterdir():
    if path.is_file():
        fd = os.open(path, os.O_RDONLY)
        try:
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            count += 1
            size += os.fstat(fd).st_size
        finally:
            os.close(fd)
print(f"dropped page cache of {count} files, {size} bytes", flush=True)
