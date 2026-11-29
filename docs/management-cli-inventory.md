# Management command inventory

This is the implementation and acceptance matrix for the management CLI.
The command paths below are registered in the current source tree. Each row
remains open until installed-system acceptance evidence is recorded. An action
is complete only after the same handler succeeds through a one-shot invocation
and the line-oriented console in each supported context. The command must
report unsupported contexts and failures accurately. The inventory is based on
Confconsole source at `181db4fcc9e63856522b579a829ec521062bc20c` and
inithooks source at `a394ed1c82fd4ea349840469bf2be061c8a20b42`.

## How to use the matrix

The source paths are relative to the Confconsole source unless prefixed
`inithooks/` or `installer/`. The **Inputs and operation** column names the
current operation and its side effects; some command handlers use shared
operations extracted from an interactive flow. **Acceptance** lists the extra
cases needed alongside the common checks below. The source-test index after the
matrix identifies relevant tests and gaps; a listed test covers only the named
behavior, not every case in its row. Group numbers refer to the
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
also has the common negative cases above. The evidence ledger records installed
checks and the cases that remain open.

### Core and main screen

| Action | Source | Availability | Inputs and operation | Command | Acceptance |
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
| Install to disk | `confconsole.py:815,2139`, `installer/README.md` | Kernel command line contains `boot=live`; compatible scripted `/usr/bin/tkl-installer`, installer dependencies and suitable disk required | The current source menu checks for `di-live`; the management command accepts `--disk`, `--scheme`, `--squashfs`, explicit confirmation and optional partition settings, then invokes a capability-checked `tkl-installer` with `--unattended` | `system install` | Group 5: P, C, I; installed system unavailable, invalid/live disk, missing squashfs and tools, failed install; actual live boot and disposable disk required |

### Backups

| Action | Source | Availability | Inputs and operation | Command | Acceptance |
| --- | --- | --- | --- | --- | --- |
| Show backup state | `confconsole.py:1578,1801` | `tklbam-status`, Hub state available | `tklbam-status --short`: 11 setup, 10 first backup, 0 status; other or timeout unavailable | `backup status` | Group 5: P, E; each code, timeout, missing executable |
| Set up backups | `confconsole.py:1405,1801` | Hub linked; setup offered for status 11 | `tklbam-init` provisions backup credentials; may require Hub account, migration or authorization | `backup setup` | Group 5: P, E, I; denied/unavailable Hub and retry |
| Create backup | `confconsole.py:1461,1514,1801` | Initialized TKLBAM | `tklbam-backup` creates backup; progress output and final exit code | `backup create` | Group 5: P, I; plan limit 12, interruption, failure and retry |
| Set or generate backup passphrase | `confconsole.py:1591,1801` | Initialized TKLBAM and Hub connection | User passphrase is confirmed, or generated and delivered once to an explicitly selected protected file or file descriptor; `tklbam-passphrase` receives it via stdin; leading and trailing whitespace rejected | `backup passphrase set` | Group 5: P, S; in both modes check confirmation mismatch, generated value delivered only to explicitly selected protected file or descriptor, permissions and existing-file handling, destination and backend failures; no secret on ordinary stdout or in logs |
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

| Action | Source | Availability | Inputs and operation | Command | Acceptance |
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
| Set the security contact | `inithooks/bin/secalerts.py`, `inithooks/bin/secalerts.sh` | Administrator access and inithooks | Email address from an argument or stdin; saves the contact, keeps the forwarding preference and protects custom root aliases | `system security-contact show` / `system security-contact set` | P, C; unset state, invalid address, custom alias refusal, forwarding enabled and disabled |
| Set locale | `plugins.d/System_Settings/Region_Config/locales.py` | `locales` tooling present | Locale; current noninteractive branch uses `LOCALE`, `locale-gen`, `update-locale`, `dpkg-reconfigure` | `system locale show` / `system locale set` | Group 3: P; invalid or unavailable locale, generation/config failure |
| Set time zone | `plugins.d/System_Settings/Region_Config/tzdata.py` | `tzdata` tooling present | Time zone; noninteractive branch writes `/etc/timezone` and invokes `dpkg-reconfigure -f noninteractive tzdata` | `system timezone show` / `system timezone set` | Group 3: P; invalid zone, missing tooling and failed configuration |
| Set keyboard | `plugins.d/System_Settings/Region_Config/keyboard.py` | `console-setup` and `keyboard-configuration`; menu offers installation if missing | Keyboard settings, package installation where accepted; `dpkg-reconfigure`, `udevadm`, restart keyboard setup | `system keyboard show` / `system keyboard set` | Group 3: P, C for package install; missing dependencies, invalid layout, apply failure |
| Choose automatic security update strategy | `plugins.d/System_Settings/Security_updates/Secupdates_adv_conf.py` | All cron-apt paths exist and active file is recognized symlink | Select default or alternate resolution strategy by changing `/etc/cron-apt/action.d/5-install` symlink | `updates strategy show` / `updates strategy set` | Group 3: P; missing paths, unknown link, non-symlink and write failure |

## Existing command and package compatibility

On the checked LAMP 19.0.5 server, `command -v turnkey` resolves to
`/usr/sbin/turnkey`, owned by the installed `inithooks` package. Its source is
`inithooks/bin/turnkey` and `inithooks/debian/rules` links it into `/usr/sbin`.
The dispatcher in the LAMP 19.0.5 baseline accepts one argument and requires
root. It executes `hubservices.py --relink` for `turnkey connect` and
`turnkey-reconfigure` for `turnkey reconfigure`; both currently launch
interactive workflows. `inithooks/docs/reconfigure.md`,
`inithooks/tests/README.md` and first-boot messaging refer to those commands.
The management dispatcher keeps `/usr/sbin/turnkey` under `inithooks`
ownership and preserves those two shortcuts.

The management CLI requires `inithooks (>= 2.3.12+8+g8b059f0)` for the
dispatcher. The `turnkey-hub` package also depends on both packages. A system
with an upgraded dispatcher and the older Confconsole backend reports that
management commands are unavailable. The legacy shortcuts still dispatch.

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

## Source-test index

These references identify source-level evidence for each inventory row. Tests
use fixtures or mocked backends unless stated otherwise. They do not establish
real server effects, external approvals, or that every acceptance case above has
passed. A targeted-evidence gap remains open until a check exercises that action.

| Action | Command | Relevant source tests or gap |
| --- | --- | --- |
| Display server and service status | `status` | `test_management_status.py`: local snapshot, failures, redaction and both modes |
| Set up backups from main screen | `backup setup` | `test_management_backup.py`: Hub requirement and pending setup |
| Create first backup from main screen | `backup create` | `test_management_backup.py`: create plan-limit failure |
| Refresh backup authorization guidance | `hub status --refresh` | `test_management_hub.py`: refresh snapshot |
| Install security updates | `updates install` | `test_management_system.py`: failed update |
| Interface list and configuration | `network interface list` / `network interface show` | `test_management_network.py`: bridge filter and disabled networking; `test_management_acceptance.py`: list and show in both modes |
| Set interface to DHCP | `network interface dhcp` | `test_management_network.py`: confirmation and failed-apply retry |
| Set static IPv4 and DNS | `network interface static` | `test_management_network.py`: validation and failed apply |
| Remove interface configuration | `network interface clear` | `test_management_network.py`: clear backend and console confirmation |
| Select main-screen adapter | `network interface default` | `test_management_acceptance.py`: display-interface change in both modes |
| Reboot | `system reboot` | `test_management_acceptance.py`: reboot success and failure in both modes, confirmation and cancellation |
| Shut down | `system shutdown` | `test_management_system.py`: confirmation and backend dispatch; `test_management_acceptance.py`: success, failure and confirmation in both modes |
| Install to disk | `system install` | `test_management_installer.py`: capability, confirmation and argument fixtures; installer `tests/test_unattended.py`, `tests/test_manual_layout.py`, `tests/test_lvm_safety.py` |
| Show backup state | `backup status` | `test_management_backup.py`: status exit codes and both modes |
| Set up backups | `backup setup` | `test_management_backup.py`: Hub requirement, setup URLs and pending/error cases |
| Create backup | `backup create` | `test_management_backup.py`: plan-limit failure and backend progress filtering |
| Set or generate backup passphrase | `backup passphrase set` | `test_management_backup.py`: destination safety, delivery order, TTY and subprocess stdin |
| Enable or disable successful backup reports | `backup reports set` | `test_management_backup.py`: enable and disable |
| List selectable backups | `backup list` | `test_management_backup.py`: incomplete entry filtering |
| Restore a backup | `backup restore` | `test_management_backup.py`: confirmation, stdin and exit codes |
| Roll back the last restore | `backup rollback` | `test_management_backup.py`: confirmation and backend failure |
| Link or reconnect Hub | `hub connect` / `hub reconnect` | `test_management_hub.py`: start/resume, poll, reconnect and pending; pending in both modes |
| Refresh Hub connection and service status | `hub status --refresh` | `test_management_hub.py`: refresh and service snapshots |
| Select Hub email | `hub email use-hub` | `test_management_hub.py`: pending and disabled states |
| Send test email | `hub email test` | `test_management_hub.py`: recipient validation and queue outcome |
| Show Hub DNS and update failure | `hub dns status` | `test_management_hub.py`: DNS snapshot |
| Get HTTPS certificate | `certificate issue` | `test_management_certificates.py`: terms, HTTP and DNS requests, input and failures |
| Configure certificate renewal | `certificate renewal show` / `certificate renewal set` | `test_management_certificates.py`: renewal and confirmation |
| Set or clear APT HTTP proxy | `network proxy show` / `network proxy set` / `network proxy clear` | `test_management_system.py`: set/show, protected file and TTY; `test_management_acceptance.py`: clear in both modes |
| Set hostname | `system hostname show` / `system hostname set` | `test_management_system.py`: invalid hostname, missing mapping and restart failure |
| Configure Confconsole autostart | `console autostart show` / `console autostart set` | `test_management_system.py`: idempotent disable |
| Set system mail forwarding | `system mail-forwarding show` / `system mail-forwarding set` | `test_management_system.py`: custom alias and successful CLI action |
| Set locale | `system locale show` / `system locale set` | `test_management_system.py`: failed apply; `test_management_acceptance.py`: successful and failed apply in both modes |
| Set time zone | `system timezone show` / `system timezone set` | `test_management_system.py`: success, invalid input and failed apply |
| Set keyboard | `system keyboard show` / `system keyboard set` | `test_management_system.py`: install consent, applied configuration and failures |
| Choose automatic security update strategy | `updates strategy show` / `updates strategy set` | `test_management_system.py`: unknown existing state; `test_management_acceptance.py`: successful change and error in both modes |

Additional registered commands support the above actions. They are listed
separately so discovery and read-only paths are included in acceptance:

| Command | Relevant source tests or gap |
| --- | --- |
| `hub pending` | `test_management_hub.py`: pending request in both modes |
| `hub poll` | `test_management_hub.py`: code input, replaced/denied/expired and linked states |
| `certificate terms` | `test_management_certificates.py`: bounded request and both modes |
| `certificate status` | `test_management_acceptance.py`: status and secret filtering in both modes |
| `certificate dns providers` | `test_management_certificates.py`: availability and provider list |
| `certificate dns fields` | `test_management_certificates.py`: provider fields, secret exclusion and both modes |
| `certificate dns install` | `test_management_certificates.py`: confirmation and install delegation |
| `backup reports show` | `test_management_backup.py`: report state changes; show needs targeted evidence |

## Evidence ledger

Evidence paths below are relative to the TurnKey project checkout. The
command-by-command audit in `.work/agent-cli-final-gates/action-matrix.md`
identifies one-shot and interactive evidence, the package used and any open
case for each command. The packages below were built for disposable QA.

- `.work/agent-cli-final-gates/debian-versioned-b5bd1a9/` records the
  dependency check with Confconsole `2.2.9+30+gb5bd1a9` and inithooks
  `2.3.12+8+g8b059f0`. The package rejected inithooks `2.3.11`, then installed
  with the matching companion packages. The installed manual and a JSON
  hostname command passed. The inithooks suite ran 359 tests at `8b059f0`, the
  installer suite ran 75 at `6b803d2`, and the Confconsole suite passed all
  391 tests with the three inspected app sources and inithooks mounted. The
  same Debian-versioned packages passed both upgrade orders in
  `.work/agent-cli-final-gates/real-version-upgrades/`.
- `.work/agent-cli-package-qa/run-bn79fy8w/` records Confconsole `6c12737`
  and inithooks `8b059f0` installed together, both upgrade orders, old
  inithooks rejection, an old backend, ownership, JSON status, console help
  and fixture-backed legacy shortcuts. Synthetic versions do not establish
  the release dependency floor.
- `.work/agent-cli-installed-qa/80208f2/` records installed help and literal
  argument handling, proxy set and clear with duplicate settings, and console
  cancellation and interruption. Status selected the expected interface and
  address for simulated default routes and an explicit interface. The route
  and address inputs were fixtures; this is not a network reconfiguration test.
- `.work/agent-cli-action-final/` records 40 passing assertions on the `80208f2`
  candidate in a disposable network-isolated LAMP container. Backup reporting,
  Confconsole autostart, update strategy and certificate renewal changed
  fixture files through one-shot JSON and interactive commands. The checks
  include unconfirmed one-shot changes and a missing renewal file. Interactive
  changes requiring confirmation used `--yes`. These checks covered local
  settings. Mail delivery, package upgrades and issuance require separate checks.
- `.work/agent-cli-action-b5bd1a9/` records installed update and power command
  dispatch, mail forwarding and local Hub DNS status in both CLI modes.
  The update and power helpers were fixtures. The real inithooks mail helper
  changed isolated alias files and preserved a custom alias.
- `.work/agent-cli-reads-b5bd1a9/` verifies read commands in both modes and
  interactive proxy changes. `.work/agent-cli-hub-b5bd1a9/` verifies linked
  refresh, DNS, email selection, test-email submission and pending reconnect
  in both modes using a controlled Hub helper. These checks record requests
  and results at the helper boundary.
- `.work/agent-cli-dns-b5bd1a9/` verifies provider listing and DNS tool
  discovery in both modes using the installed wrapper and a fixture executable.
- `.work/agent-cli-interactive-b5bd1a9/` records a real TKLBAM backup, restore
  and rollback through the interactive CLI with local storage. It also records
  Hub pairing and pending approval using the installed helper and a local TLS
  Hub fixture. Passphrase and connection-code entry were checked for echo.
- `.work/agent-cli-confconsole-ui-b5bd1a9/` records the no-adapter screen,
  Advanced Menu and confirmed quit at 60, 80 and 120 columns in a container
  without networking, plus navigation to network settings at 80 columns.
  The installed certificate wizard recovered from a bad loopback directory
  response and displayed the terms after retry. The test declined the terms.
- `.work/agent-cli-cert-final/` verifies certificate terms, TLS failure and
  retry, invalid domains, rollback, and a second attempt in both CLI modes
  using `6c12737`. The real certificate service updated configuration and
  rolled it back after a local wrapper fixture returned failure.
  `.work/agent-cli-pebble-b5bd1a9/` records the real wrapper issuing a local
  certificate with Pebble and installing a matching certificate and key. The
  test CA bypassed challenge validation and the guest used a service shim.
- `.work/agent-cli-extension-qa-6c12737/` records the installed loader running
  the WireGuard, MySQL and game-server prototypes in both modes with local
  fixture backends. It also records a command collision, an unavailable
  backend and confirmation that the package contains no prototype files.
- `.work/agent-cli-backup-qa/final-80208f2/` records installed CLI and real
  TKLBAM encrypted file backup, restore and rollback, and a MariaDB backup and
  restore of synthetic data. A separate loopback HTTPS fixture exercised Hub
  pairing and backup setup. These checks used Confconsole `80208f2`, a synthetic
  Hub and local storage; production Hub, browser approval and cloud storage
  remain untested.
- `.work/agent-cli-live-qa/run-normal-03/` and `run-lvm-fixed-01/` record
  disposable KVM installation, normal boot and LVM safety checks using
  Confconsole `5af8e94`, inithooks `8b059f0` and installer `6b803d2` with
  synthetic QA package versions. `.work/agent-cli-live-qa/run-final-dryrun/`
  records a live-media dry run with Confconsole `80208f2`, inithooks `8b059f0`
  and installer `6b803d2`; both disposable disk hashes were unchanged.
- `.work/agent-cli-live-qa/run-fixed-installed-settings/` records a guided
  install and systemd boot with the Debian-versioned `b5bd1a9` packages.
  Static configuration, DHCP, clear and DHCP recovery changed the guest's
  network settings. Static and clear also succeeded after interactive
  confirmation. The keyboard commands applied `gb` and restored `us` with
  the real Debian packages. Keyboard settings and backend success were checked
  through the CLI. Physical key output was outside the test.
- `.work/agent-cli-live-qa/run-final-interactive-install-udev/` records an
  interactive dry run, declined confirmation with the target unpartitioned,
  and confirmed guided LVM installation. The unrelated disk hash matched.
- `.work/agent-cli-live-qa/run-remaining-installed-settings-retry/` records
  interactive DHCP, display interface changes in both modes, and a confirmed
  one-shot shutdown that powered off the guest. The keyboard layout changed to
  `gb` and back to `us` through interactive confirmation. The shutdown left
  the harness without its last marker. The command receipt and serial log
  record the successful commands and guest poweroff.

The source-test index covers fixture and unit checks separately. Installed
acceptance remains open for each matrix case without matching evidence,
including external ACME challenge validation, service activation, and delivery
through linked Hub and app email services. Record environment, package identity,
observed results and cleanup for each remaining case; report genuinely
unavailable contexts as such.
