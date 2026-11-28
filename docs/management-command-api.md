# Management command API

A local extension installs a Python module under
`/usr/lib/confconsole/management-extensions/`. Its `register(registry)`
function receives the shared `management_registry.Registry` and calls
`registry.register(Command(...))`. Extensions run with the invoking user's
permissions and must be trusted as system code. The directory, each parent
component, and each `.py` module must be owned by root and must not be group
or world writable. Symlinks are rejected. A missing extension directory is
allowed; unsafe entries stop command execution with an error.

`Command` accepts a tuple `path`, a short `help` description, a `handler`, an
optional `configure(parser)` callback for argparse options, and an optional
`available()` callback. Return `True` from `available` when the command can
run; return a user-readable reason otherwise. Handlers receive `(args,
context)` and return `Result(status, data, message, exit_code)`. `Context`
provides input, output and error streams, interactive state and confirmation
state. Commands must not execute shell syntax from user input. Registry paths
must not collide with or prefix another command path.

`turnkey --json COMMAND` outputs a JSON object with `version` (currently 1),
`status` (`ok`, `pending`, `unavailable` or `error`), `data`, `message` and
`exit_code`. A nonzero process status indicates failure or an action requiring
further input. Interactive and one-shot invocation share the registry.
