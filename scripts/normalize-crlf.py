#!/usr/bin/env python3
"""Normalize CRLF line endings to LF for text files copied from a Windows checkout."""
import os
import sys

SKIP_EXT = (".png", ".jpg", ".jpeg", ".gif", ".gz", ".xz", ".zst", ".bin", ".ko", ".o", ".a", ".so", ".elf")


def normalize_file(path):
    if path.endswith(SKIP_EXT) or os.path.islink(path) or not os.path.isfile(path):
        return 0
    try:
        data = open(path, "rb").read()
    except OSError:
        return 0
    if b"\x00" in data or b"\r\n" not in data:
        return 0
    new = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    open(path, "wb").write(new)
    return 1


def normalize_tree(root):
    changed = 0
    for dirpath, dirnames, filenames in os.walk(root):
        if ".git" in dirpath.split(os.sep):
            dirnames[:] = []
            continue
        for name in filenames:
            changed += normalize_file(os.path.join(dirpath, name))
    return changed


def main(argv):
    total = 0
    for root in argv:
        if os.path.isdir(root):
            n = normalize_tree(root)
            print(f"[normalize-crlf] {root}: converted {n} files")
            total += n
        elif os.path.isfile(root):
            n = normalize_file(root)
            print(f"[normalize-crlf] {root}: converted {n} files")
            total += n
        else:
            print(f"[normalize-crlf] skip missing {root}")
    print(f"[normalize-crlf] total converted {total}")


if __name__ == "__main__":
    main(sys.argv[1:])
