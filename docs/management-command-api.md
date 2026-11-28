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

Set `requires_root=True` for commands that need administrator access. For
argument-dependent access, pass a callable `requires_root(args)` that returns
a boolean. The default is `False`. The registry checks this after parsing and
before availability checks or the handler; help remains available to all users.

`turnkey --json COMMAND` outputs a JSON object with `version` (currently 1),
`status` (`ok`, `pending`, `unavailable` or `error`), `data`, `message` and
`exit_code`. A nonzero process status indicates failure or an action requiring
further input. The option must precede the command; command arguments are preserved verbatim. In the interactive console, enter `--json COMMAND` for a structured result, or start the console with `turnkey --json` to use JSON for each command. Command and extension diagnostics go to stderr in JSON mode. Interactive and one-shot invocation share the registry.

For `status`, failed or interrupted security checks and failed probes return `error` with exit code 1. Missing helpers, unknown status and skipped checks return `unavailable` with exit code 3. A running update or backup awaiting setup returns `pending` with exit code 2 when no more severe condition is present. `ok` has exit code 0. The JSON data identifies each probe and includes the security helper result as a structured object.

## Hub and certificates

`hub connect` starts or resumes an approval request and returns its Hub URL and
connection code. Open the URL, approve the request, then run `hub poll`; in the
console it prompts for the code. For one-shot use, pass the code on standard
input, for example `printf '%s\n' "$code" | sudo turnkey --json hub poll`.
Polling checks the displayed code so a replaced request cannot be mistaken for
an earlier one. `hub pending` shows the current request; `hub reconnect --yes`
starts a new one. `hub status --refresh` retrieves current Hub service state;
without `--refresh`, status uses the local snapshot. Use `hub email use-hub`,
`hub email test RECIPIENT`, and `hub dns status` for the corresponding actions.
A pending result uses exit code 2; expired, denied and replaced requests need a
new connection attempt.

Run `certificate terms` to obtain the current terms URL. Pass that exact URL
with `certificate issue DOMAIN --challenge http-01 --terms-url URL
--accept-terms --yes` to accept the terms and request a certificate. DNS-01
uses `--challenge dns-01 --provider PROVIDER`; list providers with
`certificate dns providers` after installing DNS tools with
`certificate dns install --yes`. Run `certificate dns fields PROVIDER` to
see the packaged example fields and authentication methods; for other providers,
follow the returned Lexicon reference. Pass provider configuration as YAML on
standard input with `--credentials-stdin`. In the console, enter a
single-line JSON mapping at the hidden prompt. Without that option, the service
uses its existing provider configuration or environment credentials. A DNS
request that needs Lexicon or dnsutils requires the explicit
`--install-dns-tools` option as well as confirmation. Use `--alias` to select
an alias, or omit it to retain the existing configured alias. Use
`certificate renewal show` and `certificate renewal set enable|disable` to
inspect and change automatic renewal.

## Backups and live installation

Connect to the Hub first, then run `backup setup`. The command reports any Hub
authorization step needed before you retry. Use `backup status`, `backup list`,
and `backup create` to inspect and create backups. `backup reports show` and
`backup reports set enable|disable` control successful backup email.

Use `backup passphrase set` to enter a passphrase through protected standard
input. To generate one, supply `--generate --output-file PATH` to create a new
private file, or `--generate --output-fd FD` to write to an already opened
private regular file that is empty, at offset zero and not open in append mode.
Save the generated value: it is delivered before the backup passphrase is changed. Avoid leading or trailing whitespace in supplied
passphrases so they can be restored noninteractively.

`backup restore ID --yes --passphrase-stdin` restores a protected backup;
provide its passphrase through standard input. Omit `--passphrase-stdin` for a
backup without a passphrase. Backup and restore report recognized progress and
statistics on standard error; other backend output is omitted because it may
contain credentials or private paths. Restore replaces server data. `backup rollback
--yes` rolls back the most recent supported restore and may replace later
changes. In the interactive console, confirmation is requested when `--yes` is
absent.

From supported live media, `system install --disk /dev/sda --scheme guided
--squashfs /run/live/medium/live/filesystem.squashfs --yes` runs the scripted installer. Select a target disk carefully: installation
can destroy its contents. Pass `--force-wipe` only when you intend to erase
existing disk data. `--dry-run` simulates destructive steps; `system install
--help` lists manual partition and layout options. The command reports when a
compatible scripted installer is unavailable on the current media.

## Extension examples

The test suite contains three fixture-only prototypes under
`tests/fixtures/management_extensions/`. Each exports `register(registry)` and
uses the normal command registry in both one-shot and interactive modes.
WireGuard validates client names and passes an optional CIDR to
`wireguard-addclient`. The helper writes private configuration and does not
reliably report peer activation, so the prototype reports configuration
creation without claiming the peer is active. The MySQL prototype checks that
its configuration is readable before treating status exit 10 as disabled. The
Game Server prototype validates the selected catalog entry and requires both a
successful backend exit and the expected installation marker and game setting.
These examples are test fixtures; app maintainers can package their own trusted
extensions using the registration contract above.

The source-contract test compares the fixture assumptions with the inspected
app backend files. Run it with `TURNKEY_APP_SOURCES` set to the root of a
TurnKey app source tree; if those backends change, reassess the fixture before
updating its recorded source hashes.

The fixture `metadata.py` demonstrates a static metadata entry for the
WireGuard helper's usage command. The current registry requires a Python
`register` function and handler; the fixture uses one generic handler to run
the fixed argument list. Actions with inputs and changes need additional
adapter logic: WireGuard validates the client name and CIDR, MySQL distinguishes
its status exit codes and requires confirmation for changes, and Game Server
validates the catalog selection and checks the resulting game and marker. The
fixtures show the smallest shared-handler approach without introducing another
extension format.
