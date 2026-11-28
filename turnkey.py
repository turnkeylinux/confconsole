#!/usr/bin/python3
"""Local TurnKey management command and interactive console."""
import json
from pathlib import Path
import shlex
import sys
from management_registry import Context, Registry, Result, load_extensions
import management_status

EXTENSIONS = Path('/usr/lib/confconsole/management-extensions')


def render(result, output, json_mode=False):
    if json_mode:
        print(json.dumps({'version': 1, 'status': result.status, 'data': result.data,
                          'message': result.message, 'exit_code': result.exit_code}), file=output)
    else:
        if result.message:
            print(result.message, file=output)
        if result.data is not None:
            print(json.dumps(result.data, indent=2, ensure_ascii=False), file=output)


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    json_mode = '--json' in args
    args = [arg for arg in args if arg != '--json']
    registry = Registry()
    management_status.register(registry)
    try:
        load_extensions(registry, EXTENSIONS)
    except (OSError, ValueError, AttributeError, SyntaxError) as exc:
        result = Result('error', message='Cannot load management extensions: ' + str(exc), exit_code=1)
        render(result, sys.stdout, json_mode)
        return result.exit_code
    context = Context(sys.stdin, sys.stdout, sys.stderr)
    if args or not sys.stdin.isatty():
        result = registry.dispatch(args, context)
        render(result, sys.stdout, json_mode)
        return result.exit_code
    import readline
    def complete(text, state):
        try:
            words = shlex.split(readline.get_line_buffer()[:readline.get_begidx()]) + [text]
            options = registry.complete(words)
            return options[state] if state < len(options) else None
        except ValueError:
            return None
    readline.set_completer(complete)
    readline.parse_and_bind('tab: complete')
    context.interactive = True
    print('TurnKey management console. Enter help for commands, or exit to leave.', file=sys.stderr)
    while True:
        try:
            print('turnkey> ', end='', file=sys.stderr, flush=True)
            line = input()
            words = shlex.split(line)
        except EOFError:
            print(file=sys.stderr)
            return 0
        except KeyboardInterrupt:
            print(file=sys.stderr)
            continue
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            continue
        if not words:
            continue
        if words == ['exit'] or words == ['quit']:
            return 0
        render(registry.dispatch(words, context), sys.stdout, json_mode)


if __name__ == '__main__':
    sys.exit(main())
