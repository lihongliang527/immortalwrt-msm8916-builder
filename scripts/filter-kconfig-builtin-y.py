#!/usr/bin/env python3
"""Keep kernel options explicitly built-in (=y) in the target config.

Usage: filter-kconfig-builtin-y.py <target-config> <override-config> <output-config>

For every symbol explicitly set to =y in the target kernel config, drop any
conflicting line from the kmod-generated override config so that built-in
drivers (e.g. USB/gadget/chipidea on msm89xx without initramfs) stay built-in.
"""
import re
import sys

if len(sys.argv) != 4:
    sys.exit("usage: filter-kconfig-builtin-y.py <target> <override> <output>")

target_path, override_path, out_path = sys.argv[1:4]
builtin = set()
with open(target_path, encoding="utf-8", errors="replace") as f:
    for line in f:
        m = re.match(r"^(CONFIG_[A-Za-z0-9_]+)=y\s*$", line)
        if m:
            builtin.add(m.group(1))

sym_re = re.compile(r"CONFIG_[A-Za-z0-9_]+")
with open(override_path, encoding="utf-8", errors="replace") as src, open(out_path, "w", encoding="utf-8") as dst:
    for line in src:
        m = sym_re.search(line)
        if m and m.group(0) in builtin:
            continue
        dst.write(line)
