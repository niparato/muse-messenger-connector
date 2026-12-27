#!/usr/bin/env python3
"""Manage local secret files. Run: secrets_tool.py new|read|path|exists NAME."""
import argparse
import getpass
import os
import re
import secrets
import tempfile


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command', required=True)
    for command in ('new', 'read', 'path', 'exists'):
        p = sub.add_parser(command)
        p.add_argument('name')
        if command == 'new':
            p.add_argument('--force', action='store_true')
    args = parser.parse_args()
    if not re.fullmatch(r'[a-z0-9._-]{1,64}', args.name) or args.name in ('.', '..'):
        print('invalid name')
        return 1
    directory = os.path.expanduser(os.environ.get('MESSENGER_SECRETS_DIR') or '~/.config/muse-messenger')
    path = os.path.join(directory, args.name)
    if args.command == 'exists':
        return 0 if os.path.isfile(path) else 1
    if args.command == 'path':
        print(path)
        return 0
    if args.command == 'new' and not args.force and os.path.lexists(path):
        print('already exists (use --force to replace): ' + path)
        return 1
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        if os.name == 'posix':
            os.chmod(directory, 0o700)
        if args.command == 'read':
            value = getpass.getpass('Secret: ').strip()
            if not value:
                return 1
        else:
            value = secrets.token_urlsafe(32)
        fd, temp = tempfile.mkstemp(dir=directory, prefix='.secret-')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
                if os.name == 'posix':
                    os.fchmod(f.fileno(), 0o600)
                f.write(value + '\n')
                f.flush()
                os.fsync(f.fileno())
            if args.command == 'new' and not args.force:
                os.link(temp, path)
            else:
                os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        print(path)
        return 0
    except (OSError, EOFError):
        print('cannot write secret file: ' + path)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
