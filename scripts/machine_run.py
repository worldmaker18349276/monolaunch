#!/usr/bin/env python3
"""Run a command on a machine, given as a machine:// url or as the fields of a
roslaunch <machine> tag.

The command runs through the machine's env loader, over ssh unless the machine is
this one (same rules as roslaunch <machine>). Its exit code is passed through.

    machine_run.py machine://jt@192.168.122.140/home/jt/wks/scripts/setup.sh?=setup -- CMD...
    machine_run.py --address 192.168.122.140 --user jt \\
        --env-loader "/usr/bin/bash -c 'source /home/jt/wks/scripts/setup.sh && exec \\"\\$@\\"' --" \\
        -- CMD...
"""

import argparse
import os
import shlex
import sys

from monolaunch.monoresource import Machine, SchemeParseError


def main() -> int:
    parser = argparse.ArgumentParser(
        usage="%(prog)s [options] (URL | --address ADDR [--user U] [--password P] "
              "[--env-loader CMD]) [--] CMD...",
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("rest", nargs=argparse.REMAINDER, metavar="[URL] [--] CMD...",
                        help="machine://user:pswd@addr/path/to/env_loader.sh?arg=... (omit when "
                             "--address is given), then the command and its arguments")
    tag = parser.add_argument_group("<machine> tag fields, instead of URL")
    tag.add_argument("--address", help="host name or ip")
    tag.add_argument("--user", default="")
    tag.add_argument("--password", default="")
    tag.add_argument("--env-loader", default="",
                     help="env-loader command line, as in the tag's env-loader attribute")
    parser.add_argument("-n", "--dry-run", action="store_true", help="only print the command")
    tty = parser.add_mutually_exclusive_group()
    tty.add_argument("-t", "--tty", dest="tty", action="store_true", default=None,
                     help="force a remote tty (default: if stdin is a terminal)")
    tty.add_argument("-T", "--no-tty", dest="tty", action="store_false")
    parser.add_argument("-C", "--cwd", help="working directory on the machine")
    args = parser.parse_args()

    rest = args.rest
    try:
        if args.address:
            machine = Machine(address=args.address, user=args.user, password=args.password,
                              env_loader=tuple(shlex.split(args.env_loader)))
        else:
            if args.user or args.password or args.env_loader:
                parser.error("--user/--password/--env-loader need --address")
            if not rest or rest[0] == "--":
                parser.error("no machine given (URL or --address)")
            machine = Machine.parse(rest[0])
            rest = rest[1:]
        machine = machine.reduce_local()
    except (SchemeParseError, ValueError) as e:
        parser.error(str(e))

    command = rest[1:] if rest[:1] == ["--"] else rest
    if not command:
        parser.error("no command given")

    tt = sys.stdin.isatty() if args.tty is None else args.tty
    cmd = machine.command(command, cwd=args.cwd, tt=tt and not machine.is_local())

    if args.dry_run:
        print(shlex.join(cmd))
        return 0
    sys.stdout.flush()
    os.execvp(cmd[0], cmd)


if __name__ == "__main__":
    sys.exit(main())
