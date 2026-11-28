"""Shared command registry and privileged extension loading for turnkey."""
import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import stat
import sys
import types


@dataclass
class Result:
    status: str
    data: object = None
    message: str = ''
    exit_code: int = 0


@dataclass
class Context:
    stdin: object
    stdout: object
    stderr: object
    interactive: bool = False
    confirmed: bool = False


@dataclass
class Command:
    path: tuple[str, ...]
    help: str
    handler: object
    configure: object = lambda parser: None
    available: object = lambda: True
    requires_root: object = False


class ParseError(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ParseError(message)


class Registry:
    def __init__(self):
        self.commands = {}

    def register(self, command: Command) -> None:
        if (not command.path or command.path[0] in ('help', '?', 'exit', 'quit')
                or any(not p or p.startswith('-') or p in ('help', '?')
                       for p in command.path)):
            raise ValueError('invalid command path')
        if command.path in self.commands or any(
            path[:len(command.path)] == command.path or command.path[:len(path)] == path
            for path in self.commands
        ):
            raise ValueError('command path conflicts with an existing command')
        self.commands[command.path] = command

    def help(self, prefix=()):
        matches = [(path, cmd) for path, cmd in sorted(self.commands.items())
                   if path[:len(prefix)] == prefix]
        if not matches:
            return 'Unknown command: ' + ' '.join(prefix)
        lines = ['Commands:']
        for path, cmd in matches:
            lines.append('  ' + ' '.join(path) + '  ' + cmd.help)
        return '\n'.join(lines)

    def complete(self, words):
        prefix = tuple(words[:-1])
        fragment = words[-1] if words else ''
        return sorted({path[len(prefix)] for path in self.commands
                       if len(path) > len(prefix) and path[:len(prefix)] == prefix
                       and path[len(prefix)].startswith(fragment)})

    def dispatch(self, argv: list[str], context: Context) -> Result:
        if not argv:
            return Result('ok', message=self.help())
        if argv[0] in ('help', '?'):
            prefix = tuple(argv[1:])
            text = self.help(prefix)
            return Result('error' if text.startswith('Unknown') else 'ok', message=text,
                          exit_code=2 if text.startswith('Unknown') else 0)
        trailing_help = argv[-1] in ('--help', '-h') and '--' not in argv[:-1]
        if argv[-1] in ('help', '?'):
            prefix = tuple(argv[:-1])
            cmd = self.commands.get(prefix)
            if cmd:
                parser = Parser(prog='turnkey ' + ' '.join(prefix), add_help=False)
                cmd.configure(parser)
                try:
                    parser.parse_args([argv[-1]])
                except ParseError:
                    trailing_help = True
            elif not any(tuple(argv[:len(path)]) == path for path in self.commands):
                trailing_help = True
        if trailing_help:
            prefix = tuple(argv[:-1])
            if prefix in self.commands:
                cmd = self.commands[prefix]
                parser = Parser(prog='turnkey ' + ' '.join(prefix), description=cmd.help)
                cmd.configure(parser)
                return Result('ok', message=parser.format_help().rstrip())
            text = self.help(prefix)
            return Result('error' if text.startswith('Unknown') else 'ok', message=text,
                          exit_code=2 if text.startswith('Unknown') else 0)
        match = next((cmd for path, cmd in self.commands.items()
                      if tuple(argv[:len(path)]) == path), None)
        if not match:
            return Result('error', message='Unknown command. Use help to list commands.', exit_code=2)
        try:
            parser = Parser(prog='turnkey ' + ' '.join(match.path), add_help=False)
            match.configure(parser)
            args = parser.parse_args(argv[len(match.path):])
            root_required = (match.requires_root(args) if callable(match.requires_root)
                             else match.requires_root)
            if root_required and os.geteuid() != 0:
                return Result('error', message='Administrator privileges required. Run sudo turnkey '
                              + ' '.join(match.path) + ' with the same options.', exit_code=1)
            availability = match.available()
            if availability is not True:
                return Result('unavailable', message=str(availability or 'Command unavailable'), exit_code=3)
            return match.handler(args, context)
        except ParseError as exc:
            return Result('error', message=str(exc), exit_code=2)
        except (Exception, SystemExit) as exc:
            return Result('error', message=f'Command failed: {exc}', exit_code=1)


def _check(st, directory=False):
    if st.st_uid != 0 or st.st_mode & 0o022:
        raise PermissionError('Untrusted extension ownership or permissions')
    if not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)):
        raise PermissionError('Extension path is not a regular trusted entry')


def load_extensions(registry: Registry, directory: Path) -> None:
    """Load root-owned regular modules from a root-owned non-writable path.

    Directory descriptors and O_NOFOLLOW keep validation bound to the opened
    objects. Extensions are trusted code and execute with the caller's rights.
    """
    if not directory.is_absolute() or '..' in directory.parts:
        raise ValueError('Extension directory must be an absolute canonical path')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open('/', flags)
    try:
        _check(os.fstat(fd), True)
        for component in directory.parts[1:]:
            try:
                child = os.open(component, flags, dir_fd=fd)
            except FileNotFoundError:
                return
            os.close(fd)
            fd = child
            _check(os.fstat(fd), True)
        for name in sorted(os.listdir(fd)):
            if not name.endswith('.py'):
                continue
            module_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
            try:
                _check(os.fstat(module_fd))
                with os.fdopen(module_fd, 'rb') as source:
                    module_fd = -1
                    code = compile(source.read(), str(directory / name), 'exec')
                module = types.ModuleType('turnkey_extension_' + name[:-3])
                module.__file__ = str(directory / name)
                sys.modules[module.__name__] = module
                try:
                    exec(code, module.__dict__)
                    module.register(registry)
                except BaseException:
                    sys.modules.pop(module.__name__, None)
                    raise
            finally:
                if module_fd != -1:
                    os.close(module_fd)
    finally:
        os.close(fd)
