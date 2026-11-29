# Manage a TurnKey server from the command line

Use `turnkey` to inspect and manage the local server from a terminal or a
script. Run management commands with the privileges needed for the action;
configuration and system changes generally require root.

```sh
sudo turnkey --help
sudo turnkey status
sudo turnkey help network interface
sudo turnkey network interface show eth0
```

Run `sudo turnkey` in a terminal to open the management console. Enter `help`
to list commands, `network interface help` for a group, or a complete command
followed by `--help` for its arguments. Use Tab to complete command names and
`exit` to leave. The same command paths and arguments work in one-shot and
console use. The existing `sudo turnkey connect` and
`sudo turnkey reconfigure` shortcuts continue to open their established setup
flows; use `hub connect` inside the management console for the command-based
connection flow.

## Scripted results and confirmation

Put `--json` before the command to receive a versioned JSON result on standard
output:

```sh
sudo turnkey --json status
```

The object contains `version`, `status`, `data`, `message` and `exit_code`.
`status` is `ok`, `pending`, `unavailable` or `error`. A pending result asks
for another step, such as Hub approval. Check both `status` and the process
exit code for one-shot commands: success exits 0, while pending, unavailable,
invalid input and failed actions return nonzero. Each console result carries
its own `exit_code` in JSON; exiting the console returns 0. Progress and
diagnostics use standard error.
In the console, enter `--json status` for one structured result, or start it
with `sudo turnkey --json` to use JSON for every command.

Commands that need confirmation prompt in the console. In one-shot use, pass
`--yes` when the command offers it and you intend to perform the described
change. Check the command's help for its inputs and effect before confirming.
Network changes can interrupt a remote session; arrange another way back into
the server before applying them.

Set a proxy URL without credentials with `sudo turnkey network proxy set http://proxy.example:8080`.
For a URL with credentials, run `sudo turnkey network proxy set` and enter it
at the hidden prompt or provide it through protected standard input.

## Connect to the Hub

Run `sudo turnkey hub connect`. The command returns an approval URL and a
connection code. Open the URL, approve the connection in the Hub, then return
to the server and run `sudo turnkey hub poll` to check the current request.
`hub pending` shows its approval URL and code. If the request expired or was
denied, use `sudo turnkey hub reconnect --yes` to start again.

Use `hub poll CODE` when you want to check that the current request still has
the code you approved. To supply that check through standard input, use
`hub poll --code-stdin`.

`hub status` reads the local status snapshot. `hub status --refresh` contacts
the Hub to refresh it. `hub email use-hub`, `hub email test RECIPIENT`, and
`hub dns status` manage or inspect the corresponding services.

## Set the security contact

Use `sudo turnkey system security-contact show` to check the current address.
To change the address for system notifications and security update reports:

```sh
sudo turnkey system security-contact set admin@example.org --yes
```

You can also supply the address on standard input. The console prompts for an
address when omitted, then asks for confirmation. Your mail forwarding setting
stays in effect. With forwarding enabled, setting a new contact sends a
notification to the new address. Review any custom root mail alias before
changing the contact.

## Request an HTTPS certificate

Run `sudo turnkey certificate terms` and review the returned current terms
URL. To request a certificate with HTTP validation:

```sh
sudo turnkey certificate issue example.org --challenge http-01 \
  --terms-url 'CURRENT_TERMS_URL' --accept-terms --yes
```

Replace the domain and terms URL with the values for your request. The domain
must resolve to this server and the HTTP challenge must be reachable. For DNS
validation, use `--challenge dns-01 --provider PROVIDER`; list providers with
`certificate dns providers` and inspect the packaged example fields with
`certificate dns fields PROVIDER`. Pass a YAML credential mapping through
standard input with `--credentials-stdin`; the console accepts a single-line
JSON mapping at a hidden prompt. Protect the input source as you would any
credential. `certificate dns install --yes` installs missing DNS tools, or use
`--install-dns-tools` when issuing a certificate and confirm the operation.
Use `certificate renewal show` and `certificate renewal set enable|disable`
to inspect and change automatic renewal.

## Back up and restore

Connect to the Hub, then run `backup setup`. If the Hub requires backup storage
setup or migration, open the returned URL, complete that step and retry.
`backup status`, `backup list` and `backup create` show the current state,
list completed backups and create a backup. `backup reports show` and
`backup reports set enable|disable` control successful backup email.

Use `backup passphrase set` to supply a passphrase on standard input. In a
terminal it prompts with echo disabled and asks for confirmation. Passphrases
must be nonempty and have no leading or trailing whitespace. To generate one:

```sh
sudo turnkey backup passphrase set --generate --output-file /root/backup-passphrase
```

Choose a new path in a protected location. The command creates a private file
and writes the generated value before changing the backup passphrase. Save the
value in a safe place for restoration. Alternatively, `--output-fd FD` accepts
an open private regular file owned by the invoking user; it must be empty, at
offset zero and open for writing without append mode.

To restore a completed backup, choose its ID from `backup list`:

```sh
sudo turnkey backup restore BACKUP_ID --passphrase-stdin --yes
```

Provide the passphrase on standard input. Omit `--passphrase-stdin` for an
unprotected backup. Restore can replace files, packages and databases. The
`backup rollback --yes` command rolls back the last supported restore and can
replace changes made since then. Recognized backup and restore progress appears
on standard error; review the final result before continuing.

## Install from live media

On supported live media with a compatible unattended installer, select the
whole target disk, installation scheme and root filesystem squashfs:

```sh
sudo turnkey system install --disk /dev/sda --scheme guided \
  --squashfs /run/live/medium/live/filesystem.squashfs --yes
```

Check the disk and squashfs paths on the live system before running the
command. Installation can destroy data on the target. Add `--force-wipe` only
when you intend to erase existing disk data. Use `--dry-run` to check the
selected disk, scheme name and root filesystem path. For manual partition sizes and other layout options, use
`system install --help`.
The command reports when the live context or a compatible installer is
unavailable. On a running installed server, use the server's existing management
commands instead.

## Extend the command tree

App maintainers can add trusted local commands through the shared registry.
The [management command API](management-command-api.md) documents the
registration interface, protected extension path and example backend
contracts. Extensions run with the invoking user's permissions; install them
as trusted root-owned system code.
