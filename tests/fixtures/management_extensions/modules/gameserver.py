"""Illustrative Game Server extension; this file is a test fixture."""
import os
from pathlib import Path
import re
import subprocess
from management_registry import Command, Result

BACKEND = '/usr/local/bin/gameserver-init'
CATALOG = Path('/root/gameservers/games')
CONFIG = Path('/etc/gameserver/gameserver')
MARKER = Path('/etc/gameserver/installation.done')

def configure(parser):
    parser.add_argument('game')
    parser.add_argument('--yes', action='store_true')

def selected_game():
    try:
        # Read data, do not execute the shell configuration.
        text = CONFIG.read_text()
    except OSError:
        return None
    matches = re.findall(r'^GAME=["\']?([A-Za-z0-9_-]+)["\']?\s*$', text, re.M)
    return matches[0] if len(matches) == 1 else None

def run(args, context):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', args.game):
        return Result('error', message='Invalid game identifier.', exit_code=2)
    if not Path(BACKEND).is_file() or not (CATALOG / args.game / 'game_properties.sh').is_file():
        return Result('unavailable', message='Game installer or catalog entry unavailable.', exit_code=3)
    already_installed = MARKER.exists()
    if already_installed and selected_game() != args.game:
        return Result('error', message='Another game is already installed.', exit_code=1)
    if CONFIG.exists() and selected_game() != args.game:
        return Result('error', message='Existing game selection differs or is unreadable.', exit_code=1)
    if not args.yes and not context.confirmed:
        return Result('error', message='Explicit confirmation required.', exit_code=2)
    try:
        result = subprocess.run([BACKEND], env={**os.environ, 'GAME': args.game},
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)
    except OSError:
        return Result('error', message='Could not start game installer.', exit_code=1)
    if result.returncode or not MARKER.is_file() or selected_game() != args.game:
        return Result('error', message='Game installation did not complete.', exit_code=1)
    return Result('ok', {'game': args.game, 'already_installed': already_installed})

def register(registry):
    registry.register(Command(('game', 'install'), 'Install a selected game', run, configure))
