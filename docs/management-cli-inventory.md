# Management command inventory

This is the implementation and acceptance matrix for the proposed management
CLI. Command names below are proposed command paths, not installed commands.
Each row is open until its implementation and evidence are recorded. An action
is complete only after the same handler succeeds through a one-shot invocation
and the line-oriented console in each supported context. The command must
report unsupported contexts and failures accurately. The inventory is based on
Confconsole source at `181db4fcc9e63856522b579a829ec521062bc20c` and
inithooks source at `a394ed1c82fd4ea349840469bf2be061c8a20b42`.

## How to use the matrix

The source paths are relative to the Confconsole source unless prefixed
`inithooks/` or `installer/`. The **Inputs and operation** column names the
current operation and its side effects; a proposed command may need a shared
operation extracted from an interactive flow. **Acceptance** lists the extra
cases needed alongside the common checks below. Group numbers refer to the
management CLI wish, not to current menu positions.

For every row, record the date, environment, exact candidate package versions,
command and observed result in the evidence field during integrated acceptance.
Use disposable servers for changes to network, configuration, certificates,
backup data and power, and live media with a disposable disk for installation.
Exercise success, invalid or missing input, missing backend and nonzero backend
exit, and permission denial where applicable. Verify one-shot and console
execution, human and JSON results, meaningful exit status, and recovery after
failure. A fixture result supports source-level behavior; it does not establish
installed-system or external-service success. Mark an actually unavailable
context as unavailable, with its reason, rather than treating it as a success.

Acceptance tags: **C** means explicit confirmation before the consequential
change; **S** means verify protected input and no secret in argv, output or
logs; **E** means exercise external approval or service unavailability and a
resume or retry; **I** means interruption and retry; **N** means networking
change can disconnect the caller. `P` is the ordinary positive case; every row
also has the common negative cases above. Evidence is pending for every row.

### Core and main screen

| Action | Source | Availability | Inputs and operation | Proposed command | Acceptance |
| --- | --- | --- | --- | --- | --- |
| Display server and service status | `confconsole.py:1166` | Main screen; interface and helper availability affect displayed fields | Local app name, hostname, addresses, service URLs, Hub and DNS state, security contact, update and backup status; reads `services.txt`, netinfo, helpers and files | `status` | Group 2: P; missing interface/helper, failed status and pending Hub/backup; do not present stale data as current |
| Set up backups from main screen | `confconsole.py:1405` | Connected Hub; backup status 11, or user is prompted to link | `tklbam-init` sets up backup authorization; Hub setup may need browser action | `backup setup` | Group 5: P, E, I; missing TKLBAM, Hub disabled/setup/migration, link incomplete |
| Create first backup from main screen | `confconsole.py:1514` | Connected Hub, status 10 | `tklbam-backup` creates a backup; stream progress and preserve exit status | `backup create` | Group 5: P, I; Hub plan limit exit 12, network/backend errors |
| Refresh backup authorization guidance | `confconsole.py:1340` | Hub backup service disabled, setup or migration required, unavailable, revoked or error | `turnkey-hub status --json` refreshes remote service state after user acts in Hub | `hub status --refresh` | Group 4: P, E; error and incomplete approval |
| Install security updates | `confconsole.py:1335`, `security_update_runner.py`, `plugins.d/System_Settings/Security_updates/Security_Update.py` | Main screen on update failure, advanced menu and bundled plugin | `turnkey-install-security-updates` changes installed packages; current runner is terminal-oriented and does not return a reliable result to its caller | `updates install` | Group 3: P, C, I; failed command, missing helper, status after retry |
| Interface list and configuration | `confconsole.py:883,1005,1883`, `ifutil.py` | Interface exists; network settings enabled by `networking` in `confconsole.conf` | List filtered adapters, IPv4 config, IPv6 address, resolver information and selected display adapter | `network interface list` / `network interface show` | Group 3: P, N; no interfaces, disabled network menu, command failures |
| Set interface to DHCP | `confconsole.py:2117`, `ifutil.py` | Network settings enabled and interface exists | Interface name; `ifutil.set_dhcp` writes and applies configuration, may drop SSH | `network interface dhcp` | Group 3: P, C, N, I; failed apply and invalid interface |
| Set static IPv4 and DNS | `confconsole.py:1928`, `ifutil.py` | Network settings enabled and interface exists | Interface, IPv4 address, IPv4 netmask, optional gateway and IPv4 or IPv6 resolvers; `ifutil.set_static` persists and applies | `network interface static` | Group 3: P, C, N, I; malformed address, noncontiguous mask, off-network gateway, duplicate resolver and apply failure |
| Remove interface configuration | `confconsole.py:2077`, `ifutil.py` | Network settings enabled and interface exists | An empty static form calls `ifutil.unconfigure_if`; affects connectivity | `network interface clear` | Group 3: P, C, N; no-op and failed removal |
| Select main-screen adapter | `confconsole.py:1028,2135`, `conf.py` | Multiple adapters and a configured nondefault adapter | Interface name; `Conf.set_default_nic` edits `confconsole.conf`; changes displayed adapter, not routing | `network interface default` | Group 3: P; invalid/unconfigured interface and config-write failure |
| Reboot | `confconsole.py:2151` | Root with shutdown command | `shutdown -r now`; changes availability of whole server | `system reboot` | Group 3: P, C; cancellation and failed execution |
| Shut down | `confconsole.py:2151` | Root with shutdown command | `shutdown -h now`; stops server | `system shutdown` | Group 3: P, C; cancellation and failed execution |
| Install to disk | `confconsole.py:815,2139`, `installer/README.md` | `/usr/bin/di-live` exists and kernel command line contains `boot=live`; installer dependencies and suitable disk required | Current menu executes interactive `di-live`; scripted `tkl-installer` accepts `--disk`, `--scheme`, `--squashfs`, `--unattended` and explicit confirmation, plus optional partition settings/config | `system install` | Group 5: P, C, I; installed system unavailable, invalid/live disk, missing squashfs and tools, failed install; actual live boot and disposable disk required |

### Backups

| Action | Source | Availability | Inputs and operation | Proposed command | Acceptance |
| --- | --- | --- | --- | --- | --- |
| Show backup state | `confconsole.py:1578,1801` | `tklbam-status`, Hub state available | `tklbam-status --short`: 11 setup, 10 first backup, 0 status; other or timeout unavailable | `backup status` | Group 5: P, E; each code, timeout, missing executable |
| Set up backups | `confconsole.py:1405,1801` | Hub linked; setup offered for status 11 | `tklbam-init` provisions backup credentials; may require Hub account, migration or authorization | `backup setup` | Group 5: P, E, I; denied/unavailable Hub and retry |
| Create backup | `confconsole.py:1461,1514,1801` | Initialized TKLBAM | `tklbam-backup` creates backup; progress output and final exit code | `backup create` | Group 5: P, I; plan limit 12, interruption, failure and retry |
| Set or generate backup passphrase | `confconsole.py:1591,1801` | Initialized TKLBAM and Hub connection | User passphrase is confirmed, or generated and delivered once to an explicitly selected protected file or file descriptor; `tklbam-passphrase` receives it via stdin; trailing whitespace rejected | `backup passphrase set` | Group 5: P, S; in both modes check confirmation mismatch, generated value delivered only to explicitly selected protected file or descriptor, permissions and existing-file handling, destination and backend failures; no secret on ordinary stdout or in logs |
| Enable or disable successful backup reports | `confconsole.py:1801` | Backup menu; reporting requires system mail forwarding | Enable creates `/etc/tklbam/email-success`; disable removes it | `backup reports set` | Group 5: P; existing state, filesystem failure, report delivery prerequisite |
| List selectable backups | `confconsole.py:1707` | Linked Hub and `tklbam-list` | `tklbam-list` supplies ID, protected flag, timestamps, size and label; menu excludes incomplete/zero-sized records | `backup list` | Group 5: P, E; empty, malformed, zero-sized and failed listing |
| Restore a backup | `confconsole.py:1635,1689,1707` | Linked Hub and completed selected backup | ID and optional passphrase; `tklbam-restore --noninteractive ID` replaces files, packages and databases; legacy terminal uses PTY; exit 11 wrong passphrase, 10 version mismatch | `backup restore` | Group 5: P, C, S, I; wrong passphrase, version mismatch, failure, rollback availability |
| Roll back the last restore | `confconsole.py:1791` | `/var/backups/tklbam-rollback` exists | `tklbam-restore-rollback --force` replaces changes made since restore | `backup rollback` | Group 5: P, C, I; missing rollback, operation failure and data integrity |

### Bundled plugins

The plugin loader in `plugin.py` discovers executable `.py` files under
`plugins.d`, then presents those with a `run()` method. Plugin directories
with a single selectable item collapse automatically. The bundled
`certificate_service.py`, `dns_01.py` and `dns_config.py` are support modules,
not separate menu actions. `example.py` is a non-executable example. Individual
images may add plugins; image-specific integrations are separate from the core
commands, but their representative prototypes test the extension contract.

| Action | Source | Availability | Inputs and operation | Proposed command | Acceptance |
| --- | --- | --- | --- | --- | --- |
| Link or reconnect Hub | `confconsole.py:1371`, `plugins.d/Hub_services/hub_services.py` | inithooks Hub helper and network; disconnected main screen offers connect; linked menu offers reconnect | Calls interactive `hubservices.py --relink`; pairing requires browser approval. The current helper is interactive; derive a reusable noninteractive pairing seam | `hub connect` / `hub reconnect` | Group 4: P, E, I; pending, denied, expired, disconnected, retries and missing helper |
| Refresh Hub connection and service status | `plugins.d/Hub_services/hub_services.py:76` | Hub helper; linked menu offers refresh | `turnkey-hub status --json`; remote refresh may update local state; reports mail and backup status | `hub status --refresh` | Group 4: P, E; local versus remote, unavailable, revoked, suspended, expired and malformed helper response |
| Select Hub email | `plugins.d/Hub_services/hub_services.py:99` | Linked Hub and manual or non-Hub mail mode | `turnkey-hub use-hub --json` changes email configuration | `hub email use-hub` | Group 4: P, E; disabled mail, pending domain, helper failure |
| Send test email | `plugins.d/Hub_services/hub_services.py:153` | Connected service with a host | Recipient; `turnkey-hub test --recipient` sends an email | `hub email test` | Group 4: P, E; invalid recipient, sender not ready, helper failure |
| Show Hub DNS and update failure | `confconsole.py:1130,1166` | Hub DNS state exists | Main screen reports Hub hostname and update failure; no distinct DNS edit action in bundled Confconsole | `hub dns status` | Group 4: P; absent/stale state and DNS update failure |
| Get HTTPS certificate | `plugins.d/Lets_Encrypt/get_certificate.py`, `certificate_service.py:501` | Dehydrated, reachable ACME service, accepted terms and DNS/domain prerequisites | Domains, HTTP-01 or DNS-01, provider and credentials where required; certificate service runs issuance and changes certificate configuration | `certificate issue` | Group 4: P, C, S, E, I; terms, ACME TLS/network/JSON errors, invalid domain, provider, credentials, issuance and retry |
| Configure certificate renewal | `plugins.d/Lets_Encrypt/cert_auto_renew.py`, `certificate_service.py:316` | Certificate ready for enabling; renewal cron present | `renewal_enabled` and `set_renewal` toggle schedule | `certificate renewal show` / `certificate renewal set` | Group 4: P; no certificate, missing cron, file and service errors |
| Set or clear APT HTTP proxy | `plugins.d/Proxy_Settings/apt.py` | Bundled plugin present | Proxy URL or empty to disable; validates URL and edits `/etc/apt/apt.conf.d/80proxy` | `network proxy show` / `network proxy set` / `network proxy clear` | Group 3: P, C for clear; invalid URL, credential redaction, file failure |
| Set hostname | `plugins.d/System_Settings/hostname.py` | Bundled plugin present | Hostname; updates runtime hostname and `/etc/hostname`, `/etc/hosts`, Postfix and interfaces; optionally restarts networking and reloads Postfix | `system hostname show` / `system hostname set` | Group 3: P, C, N; validation, partial file/service failure, explicit restart choice |
| Configure Confconsole autostart | `plugins.d/System_Settings/Confconsole_autostart.py` | `~/.bashrc.d/confconsole-auto` exists for effective user | Changes executable mode of current user's autostart file | `console autostart show` / `console autostart set` | Group 3: P; missing file, effective user, mode and permission errors |
| Set system mail forwarding | `plugins.d/System_Settings/root_mail.py`, `inithooks/bin/rootmail.py` | Plugin source is non-executable at this revision and on checked LAMP image, so loader excludes it; helper may be invoked through other interfaces | Existing security contact and on/off choice; inithooks helper protects custom root alias and calls `secalerts.sh` | `system mail-forwarding show` / `system mail-forwarding set` | Group 3: P; current availability, missing contact, custom alias preserved, helper failure |
| Set locale | `plugins.d/System_Settings/Region_Config/locales.py` | `locales` tooling present | Locale; current noninteractive branch uses `LOCALE`, `locale-gen`, `update-locale`, `dpkg-reconfigure` | `system locale show` / `system locale set` | Group 3: P; invalid or unavailable locale, generation/config failure |
| Set time zone | `plugins.d/System_Settings/Region_Config/tzdata.py` | `tzdata` tooling present | Time zone; noninteractive branch writes `/etc/timezone` and invokes `dpkg-reconfigure -f noninteractive tzdata` | `system timezone show` / `system timezone set` | Group 3: P; invalid zone, missing tooling and failed configuration |
| Set keyboard | `plugins.d/System_Settings/Region_Config/keyboard.py` | `console-setup` and `keyboard-configuration`; menu offers installation if missing | Keyboard settings, package installation where accepted; `dpkg-reconfigure`, `udevadm`, restart keyboard setup | `system keyboard show` / `system keyboard set` | Group 3: P, C for package install; missing dependencies, invalid layout, apply failure |
| Choose automatic security update strategy | `plugins.d/System_Settings/Security_updates/Secupdates_adv_conf.py` | All cron-apt paths exist and active file is recognized symlink | Select default or alternate resolution strategy by changing `/etc/cron-apt/action.d/5-install` symlink | `updates strategy show` / `updates strategy set` | Group 3: P; missing paths, unknown link, non-symlink and write failure |

## Existing command and package compatibility

On the checked LAMP 19.0.5 server, `command -v turnkey` resolves to
`/usr/sbin/turnkey`, owned by the installed `inithooks` package. Its source is
`inithooks/bin/turnkey` and `inithooks/debian/rules` links it into `/usr/sbin`.
The current dispatcher accepts exactly one argument and requires root. It
executes `hubservices.py --relink` for `turnkey connect` and
`turnkey-reconfigure` for `turnkey reconfigure`; both currently launch
interactive workflows. `inithooks/docs/reconfigure.md`,
`inithooks/tests/README.md` and first-boot messaging refer to those commands.
The new command must keep this ownership and compatibility and must not create
a competing `/usr/bin/turnkey` that changes behavior with `PATH` order.

`confconsole/debian/control` currently depends on `inithooks (>= 2.3.6+24)`;
`inithooks/debian/control` recommends `confconsole (>= 2.1.0~)`, and the
`turnkey-hub` package depends on both. Source dependency declarations alone do
not prove a compatible upgrade. Group 2 must test the old dispatcher with the
new Confconsole backend, the new dispatcher with old or absent Confconsole,
and both package upgrade orders. Preserve the two legacy commands in each
supported combination; a missing new backend must give an actionable error.
Derive any dependency floor from the versions of actual built companion
packages and check installation with packages installed together. Do not claim
that an old dispatcher exposes newly added command paths.

## Extension prototypes

WireGuard `add_client.py` prompts for a name and optional traffic CIDR, invokes
`wireguard-addclient`, and optionally invokes the download-page helper. MySQL
`MySQL_Remote_SSL.py` invokes `turnkey-mysql-ssl status|enable|disable` and
uses status exit codes. Game Server `select_game.py` invokes
`gameserver-init`, which needs actual game-selection inputs and installation
completion evidence. Group 6 checks prototype fixtures against the real
backend argument, environment, exit and completion contracts, including the
game installer's no-op when `GAME` is unset. Extensions must not be loaded
from an untrusted writable path by privileged invocations. Prototype fixtures
are not installed as app integrations.

## Evidence ledger

All rows above are **pending**. Group 7 records action-specific proof for both
interfaces and supported contexts here or in a linked persistent evidence
bundle, including exact source commits, package versions and hashes, fixture
versus actual backend, command, result, expected failure and cleanup. The
baseline Confconsole suite passed 214 tests in a dependency-equipped LAMP test
server before implementation; that baseline is not acceptance evidence for new
commands. Live-media installation, Hub browser approval and real backup restore
require their own attributable acceptance evidence.
