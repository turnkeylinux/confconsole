#!/usr/bin/python3
"""Local TurnKey management command and interactive console."""
import json
import os
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
import shlex
import sys
from management_registry import Context, Registry, Result, load_extensions
import management_status
import management_network
import management_system
import management_hub
import management_certificates
import management_backup
import management_installer

EXTENSIONS = Path('/usr/lib/confconsole/management-extensions')


@contextmanager
def diagnostics_only():
    """Keep Python and inherited subprocess output off structured stdout."""
    try:
        source_fd = sys.stdout.fileno()
        target_fd = sys.stderr.fileno()
    except (AttributeError, OSError, ValueError):
        with redirect_stdout(sys.stderr):
            yield
        return
    sys.stdout.flush()
    saved = os.dup(source_fd)
    try:
        os.dup2(target_fd, source_fd)
        with redirect_stdout(sys.stderr):
            yield
    finally:
        os.dup2(saved, source_fd)
        os.close(saved)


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
    json_mode = bool(args and args[0] == '--json')
    if json_mode:
        args.pop(0)
    registry = Registry()
    management_status.register(registry)
    management_network.register(registry)
    management_system.register(registry)
    management_hub.register(registry)
    management_certificates.register(registry)
    management_backup.register(registry)
    management_installer.register(registry)
    try:
        with diagnostics_only():
            load_extensions(registry, EXTENSIONS)
    except (Exception, SystemExit) as exc:
        result = Result('error', message='Cannot load management extensions: ' + str(exc), exit_code=1)
        render(result, sys.stdout, json_mode)
        return result.exit_code
    context = Context(sys.stdin, sys.stdout, sys.stderr)

    def dispatch(words, structured):
        context.stdout = sys.stderr if structured else sys.stdout
        try:
            if structured:
                with diagnostics_only():
                    return registry.dispatch(words, context)
            return registry.dispatch(words, context)
        except KeyboardInterrupt:
            return Result('error', message='Command interrupted.', exit_code=130)
        except (Exception, SystemExit) as exc:
            return Result('error', message=f'Command failed: {exc}', exit_code=1)
    if args or not sys.stdin.isatty():
        result = dispatch(args, json_mode)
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
            prompt = 'turnkey> '
            # Give Readline the prompt it needs to redraw the input line.
            # Keep prompts on stderr when stdout is redirected for results.
            if not sys.stdout.isatty():
                print(prompt, end='', file=sys.stderr, flush=True)
                prompt = ''
            line = input(prompt)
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
        structured = json_mode or words[0] == '--json'
        if words[0] == '--json':
            words.pop(0)
        render(dispatch(words, structured), sys.stdout, structured)


if __name__ == '__main__':
    sys.exit(main())
