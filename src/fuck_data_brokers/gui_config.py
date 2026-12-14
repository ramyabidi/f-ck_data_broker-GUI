"""Persistent, non-secret settings for the desktop interface."""

import json
import os
import tempfile
from pathlib import Path


DEFAULTS = {
    'data_home': '',
    'smtp_host': '',
    'smtp_port': '587',
    'smtp_user': '',
    'smtp_ssl': False,
    'imap_host': '',
    'imap_folders': 'INBOX',
    'browser_path': '',
    'theme': 'dark',
}

ENVIRONMENT = {
    'data_home': 'FDB_HOME',
    'smtp_host': 'FDB_SMTP_HOST',
    'smtp_port': 'FDB_SMTP_PORT',
    'smtp_user': 'FDB_SMTP_USER',
    'imap_host': 'FDB_IMAP_HOST',
    'imap_folders': 'FDB_IMAP_FOLDERS',
    'browser_path': 'FDB_BROWSER',
}


def settings_path():
    return Path.home() / '.fuck_data_brokers' / 'gui.json'


def load(path=None):
    """Load saved settings, surfacing corrupt files instead of silently replacing them."""
    file = Path(path or settings_path())
    if not file.exists():
        settings = dict(DEFAULTS)
        for key, name in ENVIRONMENT.items():
            settings[key] = os.environ.get(name, settings[key])
        settings['smtp_ssl'] = os.environ.get('FDB_SMTP_SSL') == '1'
        return settings
    try:
        saved = json.loads(file.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, ValueError) as problem:
        raise ValueError('Could not read desktop settings at ' + str(file) + ': ' + str(problem)) from None
    if not isinstance(saved, dict):
        raise ValueError('Desktop settings must contain a JSON object: ' + str(file))
    result = dict(DEFAULTS)
    for key in DEFAULTS:
        if key in saved:
            result[key] = saved[key]
    if result['theme'] not in ('system', 'light', 'dark'):
        raise ValueError('The saved desktop theme must be "system", "light" or "dark".')
    if not isinstance(result['smtp_ssl'], bool):
        raise ValueError('The saved SMTP SSL setting must be true or false.')
    return result


def validate(settings):
    """Check fields the underlying application actually supports."""
    result = dict(DEFAULTS)
    for key in result:
        if key in ('smtp_ssl',):
            result[key] = settings.get(key) is True
        else:
            result[key] = str(settings.get(key, result[key]) or '').strip()
    if result['theme'] not in ('system', 'light', 'dark'):
        raise ValueError('Choose system, light or dark theme.')
    if result['smtp_port']:
        try:
            port = int(result['smtp_port'])
        except ValueError:
            raise ValueError('SMTP port must be a whole number between 1 and 65535.') from None
        if not 1 <= port <= 65535:
            raise ValueError('SMTP port must be a whole number between 1 and 65535.')
        result['smtp_port'] = str(port)
    if result['smtp_host'] and (len(result['smtp_host']) > 253 or any(c.isspace() for c in result['smtp_host'])):
        raise ValueError('SMTP host must be a hostname or IP address without spaces.')
    if result['imap_host'] and (len(result['imap_host']) > 253 or any(c.isspace() for c in result['imap_host'])):
        raise ValueError('IMAP host must be a hostname or IP address without spaces.')
    if result['browser_path'] and not Path(result['browser_path']).is_file():
        raise ValueError('The selected browser executable does not exist.')
    return result


def save(settings, path=None):
    """Atomically save supported settings; app passwords are deliberately not accepted or written."""
    result = validate(settings)
    file = Path(path or settings_path())
    file.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(file.parent, 0o700)
    except OSError:
        pass
    descriptor, temporary = tempfile.mkstemp(prefix='gui-', suffix='.tmp', dir=str(file.parent))
    try:
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as output:
            json.dump(result, output, indent=2, ensure_ascii=False)
            output.write('\n')
        os.replace(temporary, file)
        try:
            os.chmod(file, 0o600)
        except OSError:
            pass
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return result


def apply_environment(settings):
    """Apply saved, supported settings for the lifetime of this process."""
    for key, name in ENVIRONMENT.items():
        value = str(settings.get(key) or '').strip()
        if value:
            os.environ[name] = value
        else:
            os.environ.pop(name, None)
    if settings.get('smtp_ssl'):
        os.environ['FDB_SMTP_SSL'] = '1'
    else:
        os.environ.pop('FDB_SMTP_SSL', None)


def system_theme():
    """Return the Windows app theme preference, falling back to light elsewhere."""
    if os.name != 'nt':
        return 'light'
    try:
        import winreg
        key_path = r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            use_light, _ = winreg.QueryValueEx(key, 'AppsUseLightTheme')
    except (ImportError, OSError):
        return 'light'
    return 'light' if use_light else 'dark'
