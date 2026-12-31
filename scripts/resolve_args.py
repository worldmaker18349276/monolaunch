#!/usr/bin/env python3
"""
launch-prefix of a node to resolve resource URIs in its arguments, and create directories,
see `resolve_args` of monolaunch.

usage: resolve_args.py <uris num> <uris>* <mkdirs num> <mkdirs>* <forward cmd>

example:
```
rosrun monolaunch resolve_args.py 1 ros_home://op 1 ros_home://op $(which echo) _op_dir:=ros_home://op
```
"""

import os
import re
import sys
from typing import List

from monolaunch.monoparam import retrieve_resource


def resolve_uri(uri: str, cmd: List[str]) -> List[str]:
    pattern = re.compile(r"([\w~/]*:=)?" + re.escape(uri))
    matches = [pattern.fullmatch(arg) for arg in cmd]
    if not any(matches):
        raise ValueError(f"[resolve_args] {uri!r} is not an argument of the node: {cmd}")
    path = str(retrieve_resource(uri))
    return [(m.group(1) or "") + path if m else arg for m, arg in zip(matches, cmd)]

def take(args: List[str]) -> List[str]:
    """pop `<num> <args>*` from args"""
    num = int(args.pop(0))
    taken = args[:num]
    del args[:num]
    return taken

def main():
    cmd = sys.argv[1:]
    uris = take(cmd)
    mkdirs = take(cmd)
    for uri in uris:
        cmd = resolve_uri(uri, cmd)
    for uri in mkdirs:
        os.makedirs(retrieve_resource(uri), exist_ok=True)
    os.execvp(cmd[0], cmd) # it may be another launch-prefix, which starts with rosrun

if __name__ == "__main__":
    main()
