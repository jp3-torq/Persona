"""Local, explicitly configured Persona connections (Python 3.9+).

No raw Computer History activity is imported. SharePoint operations are read-only.
The local folder mode verifies local access, not OneDrive cloud synchronization.
Graph uses a user-started public-client device flow, never an embedded client secret.
Reference contracts checked 2026-12-14:
https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-device-code
https://learn.microsoft.com/en-us/graph/api/site-getbypath?view=graph-rest-1.0
https://learn.microsoft.com/en-us/graph/api/drive-list?view=graph-rest-1.0
https://learn.microsoft.com/en-us/graph/api/driveitem-list-children?view=graph-rest-1.0
Computer History: the installed host skill and computer_history_status tool.
"""
import copy
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit, unquote
from urllib.request import Request, HTTPRedirectHandler, build_opener

LIMIT = 50
MAX_JSON = 1024 * 1024
SCOPES = 'https://graph.microsoft.com/Sites.Read.All offline_access'
_LOCK = threading.RLock()


def _stamp(value=None):
    return datetime.fromtimestamp(time.time() if value is None else value, timezone.utc).isoformat()


def _when(value):
    if not isinstance(value, str):
        raise ValueError('Use an ISO timestamp with a timezone.')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            raise ValueError()
        return parsed.timestamp()
    except (ValueError, OverflowError):
        raise ValueError('Use an ISO timestamp with a timezone.') from None


def _text(value, field, maximum=500):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise ValueError('Enter a valid ' + field + '.')
    return value.strip()


def _private(path, directory=False):
    info = path.lstat()
    if not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)):
        raise ValueError('Private connection storage must not be a symbolic link.')
    if os.name == 'posix' and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError('Connection storage must be accessible only by its owner.')


def _write(path, value):
    if path.exists() or path.is_symlink():
        _private(path)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            os.chmod(temp, 0o600)
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _read(path):
    if not path.exists() and not path.is_symlink():
        return {}
    _private(path)
    if path.stat().st_size > MAX_JSON:
        raise ValueError('Connection configuration is too large.')
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError('Invalid connection configuration.')
    return value


def _directory(value):
    path = Path(_text(value, 'absolute folder path', 4096)).expanduser()
    if not path.is_absolute() or path.is_symlink():
        raise ValueError('Choose an absolute folder path, not a symbolic link.')
    path = path.resolve(strict=True)
    if not path.is_dir():
        raise ValueError('Choose an existing folder.')
    # Opening the directory tests access without reading file contents.
    with os.scandir(path) as entries:
        next(entries, None)
    return path


def sharepoint_url(value):
    """Return an ordinary commercial SharePoint site URL, never a sharing link."""
    raw = _text(value, 'SharePoint site URL', 1000)
    parsed = urlsplit(raw)
    if (parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port
            or parsed.query or parsed.fragment or not parsed.hostname
            or not re.fullmatch(r'[a-z0-9][a-z0-9-]*\.sharepoint\.com', parsed.hostname)):
        raise ValueError('Use an https://tenant.sharepoint.com/sites/Name site URL.')
    path = unquote(parsed.path).rstrip('/')
    if path and not re.fullmatch(r'/(?:sites|teams)/[^/\\?#\x00-\x1f]+', path):
        raise ValueError('Use the site URL, not a file, sharing link, or library URL.')
    if path.rsplit('/', 1)[-1] in ('.', '..'):
        raise ValueError('Invalid SharePoint site path.')
    return 'https://' + parsed.hostname + quote(path, safe='/'), parsed.hostname, path or '/'


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class RemoteError(Exception):
    def __init__(self, code, status=0):
        self.code = code
        self.status = status
        super().__init__(code)


def _request_json(method, url, form=None, token=None):
    """Fixed-host HTTPS only; redirects are rejected before credentials can follow."""
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.hostname not in ('login.microsoftonline.com', 'graph.microsoft.com')
            or parsed.username or parsed.password or parsed.port or parsed.fragment):
        raise ValueError('Unsupported Microsoft endpoint.')
    headers = {'Accept': 'application/json'}
    payload = None
    if form is not None:
        payload = urlencode(form).encode('ascii')
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
    if token:
        headers['Authorization'] = 'Bearer ' + token
    request = Request(url, data=payload, headers=headers, method=method)
    try:
        with build_opener(_NoRedirect()).open(request, timeout=12) as response:
            raw = response.read(MAX_JSON + 1)
    except HTTPError as error:
        # Never expose provider error text, request URLs, or tokens.
        code = 'http_' + str(error.code)
        try:
            body = json.loads(error.read(MAX_JSON).decode('utf-8'))
            oauth = body.get('error')
            if oauth in ('authorization_pending', 'authorization_declined', 'access_denied',
                         'expired_token', 'bad_verification_code', 'slow_down', 'invalid_grant'):
                code = oauth
        except (ValueError, TypeError, UnicodeError):
            pass
        raise RemoteError(code, error.code) from None
    except (URLError, TimeoutError, OSError):
        raise RemoteError('network_unavailable') from None
    if len(raw) > MAX_JSON:
        raise RemoteError('response_too_large')
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError):
        raise RemoteError('invalid_response') from None
    if not isinstance(data, dict):
        raise RemoteError('invalid_response')
    return data


class Connections:
    def __init__(self, home):
        self.home = Path(home).expanduser()
        if self.home.is_symlink():
            raise ValueError('Choose a private data directory, not a symbolic link.')
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        _private(self.home, directory=True)
        self.home = self.home.resolve()
        self.state_path = self.home / 'connections.json'
        self.secret_path = self.home / 'connections-secrets.json'

    @contextmanager
    def _locked(self):
        # CLI and local site processes may use the same directory simultaneously.
        with _LOCK:
            path = self.home / 'connections.lock'
            flags = os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
            descriptor = os.open(path, flags, 0o600)
            try:
                _private(path)
                if os.name == 'posix':
                    import fcntl
                    fcntl.flock(descriptor, fcntl.LOCK_EX)
                yield
            finally:
                os.close(descriptor)

    def _load(self):
        return _read(self.state_path), _read(self.secret_path)

    def _save(self, state, secret):
        # Secret first. Interrupted public state writes can be retried; no tokens in state.
        _write(self.secret_path, secret)
        _write(self.state_path, state)

    def public_status(self):
        with self._locked():
            state, _ = self._load()
            result = {provider: copy.deepcopy(state.get(provider, {'status': 'not_configured'}))
                      for provider in ('sharepoint', 'computer_history')}
            for provider, entry in result.items():
                if provider == 'computer_history' and entry.get('reported_at'):
                    entry['report_stale'] = time.time() - _when(entry['reported_at']) > 300
                    latest = entry.get('latest_segment_modified_at')
                    entry['activity_stale'] = not latest or time.time() - _when(latest) > 86400
                if provider == 'sharepoint' and entry.get('mode') == 'host_connector':
                    entry['report_stale'] = time.time() - _when(entry['reported_at']) > 300
                if provider == 'sharepoint' and entry.get('status') == 'awaiting_sign_in':
                    if _when(entry['expires_at']) <= time.time():
                        entry['status'] = 'sign_in_expired'
                if entry.get('verified_at'):
                    entry['verification_age_seconds'] = max(0, int(time.time() - _when(entry['verified_at'])))
            return result

    def action(self, provider, action, data):
        if provider not in ('sharepoint', 'computer_history') or not isinstance(data, dict):
            raise ValueError('Unsupported connection provider or request.')
        with self._locked():
            state, secret = self._load()
            if action == 'disconnect':
                state.pop(provider, None)
                secret.pop(provider, None)
                self._save(state, secret)
                return {'status': 'not_configured', 'message': 'Local configuration and credentials removed. Remote consent is unchanged.'}
            try:
                if provider == 'sharepoint':
                    result = self._sharepoint(action, data, state, secret)
                else:
                    result = self._history(action, data, state)
            except RemoteError as error:
                item = state.setdefault(provider, {})
                item.update(status='error', error=error.code, checked_at=_stamp())
                if error.status in (401, 403):
                    item['message'] = 'Microsoft access was denied. Reconnect or ask your administrator about the selected scope.'
                else:
                    item['message'] = 'The connection check failed. Retry or reconnect; no work data was changed.'
                self._save(state, secret)
                return copy.deepcopy(item)
            except OSError:
                item = state.setdefault(provider, {})
                item.update(status='error', error='local_access_unavailable', checked_at=_stamp(),
                            message='The selected local folder is unavailable. Check its location and access, then retry.')
                self._save(state, secret)
                return copy.deepcopy(item)
            self._save(state, secret)
            return result

    def _sharepoint(self, action, data, state, secret):
        if action == 'connect_host':
            from dot_cloud import cloud_url
            folder = cloud_url(data.get('folder_url', ''))
            reported = _when(data.get('reported_at'))
            if not time.time() - 300 <= reported <= time.time() + 60:
                raise ValueError('Use a host cloud-folder check from the last five minutes.')
            if data.get('operation') != 'list_folder_items' or data.get('succeeded') is not True:
                raise ValueError('Provide a successful folder-list result from the host SharePoint connector.')
            count = data.get('item_count')
            if type(count) is not int or not 0 <= count <= 1000 or type(data.get('truncated')) is not bool:
                raise ValueError('Provide the actual bounded item count and truncation flag.')
            secret.pop('sharepoint', None)
            state['sharepoint'] = dict(mode='host_connector', status='host_read_reported', folder_url=folder,
                reported_at=_stamp(reported), item_count=count, truncated=data['truncated'], report_authenticated=False,
                message='The assistant reports a successful cloud-folder read. Persona holds no Microsoft credentials; future checks use the host connector.')
            return copy.deepcopy(state['sharepoint'])
        if action == 'connect_local':
            folder = _directory(data.get('path'))
            url = sharepoint_url(data['site_url'])[0] if data.get('site_url') else ''
            secret.pop('sharepoint', None)
            state['sharepoint'] = dict(mode='synced_folder', status='local_folder_verified', path=str(folder),
                                      site_url=url, verified_at=_stamp(),
                                      message='Local folder access verified. Cloud synchronization and SharePoint permissions are not verified.')
            return copy.deepcopy(state['sharepoint'])
        if action == 'begin':
            tenant = _text(data.get('tenant_id'), 'Microsoft tenant ID', 253)
            if not (tenant == 'organizations' or re.fullmatch(r'[0-9a-fA-F-]{36}', tenant)
                    or re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9.-]*\.[a-zA-Z]{2,}', tenant)):
                raise ValueError('Use a tenant ID, tenant domain, or organizations.')
            client = _text(data.get('client_id'), 'application client ID', 36)
            if not re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', client):
                raise ValueError('Use the Application (client) ID from a public-client Entra app registration.')
            url, host, site_path = sharepoint_url(data.get('site_url'))
            response = _request_json('POST', self._login(tenant, 'devicecode'),
                                     {'client_id': client, 'scope': SCOPES})
            device = _text(response.get('device_code'), 'device authorization response', 8192)
            code = _text(response.get('user_code'), 'sign-in code', 100)
            verification = urlsplit(response.get('verification_uri', ''))
            if verification.scheme != 'https' or verification.netloc not in ('microsoft.com', 'www.microsoft.com', 'login.microsoftonline.com'):
                raise RemoteError('invalid_response')
            expires = self._seconds(response.get('expires_in'), 1800)
            interval = self._seconds(response.get('interval', 5), 60)
            now = time.time()
            secret['sharepoint'] = dict(tenant_id=tenant, client_id=client, device_code=device,
                                       device_expires=now + expires, interval=interval, next_poll=now + interval)
            state['sharepoint'] = dict(mode='graph', status='awaiting_sign_in', site_url=url,
                                      hostname=host, site_path=site_path, user_code=code,
                                      verification_uri=response['verification_uri'], expires_at=_stamp(now + expires),
                                      interval=interval, requested_scope='Sites.Read.All (read-only)',
                                      message='Complete Microsoft sign-in. Your organization may require administrator consent.')
            return copy.deepcopy(state['sharepoint'])
        item = state.get('sharepoint', {})
        if not item:
            raise ValueError('Configure SharePoint first.')
        if item.get('mode') == 'host_connector':
            raise ValueError('Run the host SharePoint folder-list tool again and pass a new connect_host receipt. Persona cannot invoke the host connector itself.')
        if item.get('mode') == 'synced_folder':
            if action not in ('verify', 'list'):
                raise ValueError('This action requires a Microsoft Graph connection.')
            folder = _directory(item['path'])
            files, truncated = self._local_items(folder)
            item.update(status='local_folder_verified', verified_at=_stamp())
            item.pop('error', None)
            return dict(item, items=files, truncated=truncated,
                        message='Local metadata only; this does not verify cloud synchronization.')
        credentials = secret.get('sharepoint', {})
        if action == 'poll':
            if not credentials.get('device_code'):
                if credentials.get('access_token'):
                    return copy.deepcopy(item)
                raise ValueError('Start Microsoft sign-in first.')
            now = time.time()
            if now >= credentials['device_expires']:
                credentials.pop('device_code', None)
                item.update(status='sign_in_expired', message='The sign-in code expired. Start sign-in again.')
                return copy.deepcopy(item)
            if now < credentials['next_poll']:
                return dict(item, retry_after=max(1, int(credentials['next_poll'] - now) + 1))
            credentials['next_poll'] = now + credentials['interval']
            try:
                response = _request_json('POST', self._login(credentials['tenant_id'], 'token'),
                                         {'client_id': credentials['client_id'], 'device_code': credentials['device_code'],
                                          'grant_type': 'urn:ietf:params:oauth:grant-type:device_code'})
            except RemoteError as error:
                if error.code in ('authorization_pending', 'slow_down'):
                    if error.code == 'slow_down':
                        credentials['interval'] += 5
                        credentials['next_poll'] = now + credentials['interval']
                    item.update(status='awaiting_sign_in', interval=credentials['interval'])
                    return dict(item, retry_after=credentials['interval'])
                credentials.pop('device_code', None)
                raise
            self._accept_token(credentials, response)
            credentials.pop('device_code', None)
            for field in ('user_code', 'verification_uri', 'expires_at', 'error'):
                item.pop(field, None)
            item.update(status='authenticated', authenticated_at=_stamp(),
                        message='Microsoft sign-in succeeded. Select a library and folder to verify read access.')
            return copy.deepcopy(item)
        if action == 'libraries':
            token = self._token(credentials)
            site = _request_json('GET', 'https://graph.microsoft.com/v1.0/sites/' + item['hostname'] + ':' + quote(item['site_path'], safe='/'), token=token)
            site_id = _text(site.get('id'), 'site response ID', 500)
            response = _request_json('GET', 'https://graph.microsoft.com/v1.0/sites/' + quote(site_id, safe='') + '/drives?$select=id,name,webUrl&$top=50', token=token)
            values = self._values(response)
            libraries = [dict(id=_text(x.get('id'), 'library ID'), name=str(x.get('name', 'Library'))[:250]) for x in values[:LIMIT]]
            item.update(site_id=site_id, libraries=libraries, status='site_verified', verified_at=_stamp(),
                        message='Site read access verified. Choose a library and folder.')
            item.pop('error', None)
            return dict(item, truncated=bool(response.get('@odata.nextLink')) or len(values) > LIMIT)
        if action == 'select':
            drive = _text(data.get('drive_id'), 'library ID')
            if drive not in {x['id'] for x in item.get('libraries', [])}:
                raise ValueError('Choose a library returned by this site connection.')
            folder = data.get('folder_path', '')
            if not isinstance(folder, str) or len(folder) > 1500 or '\\' in folder or any(ord(c) < 32 for c in folder):
                raise ValueError('Use a path inside the selected library.')
            folder = folder.strip('/')
            if any(part in ('.', '..', '') for part in folder.split('/')) and folder:
                raise ValueError('Use a path inside the selected library without dot segments.')
            # Resolve first; a failed selection does not replace a known-good folder.
            token = self._token(credentials)
            address = '/root' + (':/' + quote(folder, safe='/') if folder else '')
            resolved = _request_json('GET', 'https://graph.microsoft.com/v1.0/drives/' + quote(drive, safe='') + address + '?$select=id,name,folder', token=token)
            if not isinstance(resolved.get('folder'), dict):
                raise ValueError('The selected item is not a folder.')
            folder_id = _text(resolved.get('id'), 'folder ID')
            item.update(drive_id=drive, folder_path=folder, folder_id=folder_id)
            action = 'verify'
        if action in ('verify', 'list'):
            if not item.get('drive_id') or not item.get('folder_id'):
                raise ValueError('Select a library and folder first.')
            token = self._token(credentials)
            response = _request_json('GET', 'https://graph.microsoft.com/v1.0/drives/' + quote(item['drive_id'], safe='')
                                     + '/items/' + quote(item['folder_id'], safe='')
                                     + '/children?$select=id,name,size,lastModifiedDateTime,folder,file&$top=50', token=token)
            values = self._values(response)
            items = [dict(id=str(x.get('id', ''))[:500], name=str(x.get('name', ''))[:250],
                          kind='folder' if 'folder' in x else 'file', size=x.get('size'),
                          modified_at=x.get('lastModifiedDateTime')) for x in values[:LIMIT]]
            item.update(status='read_verified', verified_at=_stamp(),
                        message='Read access verified for the selected folder. File contents were not read; write access is not configured.')
            item.pop('error', None)
            return dict(item, items=items, truncated=bool(response.get('@odata.nextLink')) or len(values) > LIMIT)
        raise ValueError('Unsupported SharePoint action.')

    @staticmethod
    def _login(tenant, endpoint):
        return 'https://login.microsoftonline.com/' + quote(tenant, safe='') + '/oauth2/v2.0/' + endpoint

    @staticmethod
    def _seconds(value, maximum):
        if type(value) is not int or not 1 <= value <= maximum:
            raise RemoteError('invalid_response')
        return value

    @staticmethod
    def _values(response):
        value = response.get('value')
        if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
            raise RemoteError('invalid_response')
        return value

    def _accept_token(self, credentials, response):
        token = response.get('access_token')
        if (not isinstance(token, str) or not token or len(token) > 32768 or any(ord(c) < 32 for c in token)
                or str(response.get('token_type', '')).lower() != 'bearer'):
            raise RemoteError('invalid_response')
        expires = self._seconds(response.get('expires_in'), 172800)
        credentials.update(access_token=token, token_expires=time.time() + expires)
        if response.get('refresh_token'):
            credentials['refresh_token'] = _text(response['refresh_token'], 'refresh response', 32768)

    def _token(self, credentials):
        if credentials.get('access_token') and credentials.get('token_expires', 0) > time.time() + 30:
            return credentials['access_token']
        if credentials.get('refresh_token'):
            response = _request_json('POST', self._login(credentials['tenant_id'], 'token'),
                                     {'client_id': credentials['client_id'], 'grant_type': 'refresh_token',
                                      'refresh_token': credentials['refresh_token'], 'scope': SCOPES})
            self._accept_token(credentials, response)
            return credentials['access_token']
        raise RemoteError('sign_in_required', 401)

    @staticmethod
    def _local_items(folder):
        items = []
        truncated = False
        with os.scandir(folder) as entries:
            for index, entry in enumerate(entries):
                if index >= LIMIT:
                    truncated = True
                    break
                if entry.is_symlink():
                    continue
                info = entry.stat(follow_symlinks=False)
                if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                    continue
                items.append(dict(name=entry.name, kind='folder' if stat.S_ISDIR(info.st_mode) else 'file',
                                  size=info.st_size, modified_at=_stamp(info.st_mtime)))
        return sorted(items, key=lambda x: x['name'].casefold()), truncated

    def _history(self, action, data, state):
        if action == 'connect':
            root = _directory(data.get('root'))
            receipt = data.get('receipt')
            if not isinstance(receipt, dict) or receipt.get('state') not in ('running', 'paused', 'stopped'):
                raise ValueError('Provide the actual Computer History status object from the desktop host.')
            reported = _when(data.get('reported_at'))
            if reported > time.time() + 60 or reported < time.time() - 300:
                raise ValueError('Run the host status check again; its report must be within five minutes.')
            receipt_root = _directory(receipt.get('eventStreamRootPath'))
            if receipt_root != root:
                raise ValueError('Selected folder does not match the host status report.')
            for field in ('currentSegmentEventsPath', 'currentSegmentMetadataPath'):
                if receipt.get(field):
                    path = Path(_text(receipt[field], 'reported segment path', 4096))
                    try:
                        path.resolve().relative_to(root / 'segments')
                    except ValueError:
                        raise ValueError('The reported segment is outside the selected root.') from None
            item = dict(root=str(root), reported_state=receipt['state'], reported_at=_stamp(reported),
                        report_authenticated=False)
            self._verify_history(item)
            state['computer_history'] = item
            return copy.deepcopy(item)
        if action == 'verify':
            item = state.get('computer_history')
            if not item:
                raise ValueError('Connect Computer History through the desktop host first.')
            try:
                self._verify_history(item)
            except ValueError:
                item.update(status='error', error='local_metadata_unavailable', checked_at=_stamp(),
                            message='Computer History segment metadata is unavailable. Check the selected root in the desktop host.')
            return copy.deepcopy(item)
        raise ValueError('Unsupported Computer History action.')

    @staticmethod
    def _verify_history(item):
        root = _directory(item['root'])
        segments = root / 'segments'
        if not segments.is_dir() or segments.is_symlink():
            raise ValueError('The selected Computer History root has no readable segments folder.')
        latest = None
        inspected = 0
        truncated = False
        with os.scandir(segments) as entries:
            for index, entry in enumerate(entries):
                if index >= 1000:
                    truncated = True
                    break
                if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    continue
                metadata = Path(entry.path) / 'metadata.json'
                events = Path(entry.path) / 'events.jsonl'
                if metadata.is_symlink() or events.is_symlink() or not metadata.is_file() or not events.is_file():
                    continue
                if metadata.stat().st_size > MAX_JSON:
                    continue
                try:
                    # Validate metadata only; raw event bytes are never read.
                    value = json.loads(metadata.read_text(encoding='utf-8'))
                    if not isinstance(value, dict):
                        continue
                    with events.open('rb'):
                        pass
                except (OSError, ValueError, UnicodeError):
                    continue
                inspected += 1
                changed = max(metadata.stat().st_mtime, events.stat().st_mtime)
                latest = changed if latest is None else max(latest, changed)
        item.update(verified_at=_stamp(), verified_segments=inspected, scan_truncated=truncated,
                    status='local_metadata_verified' if inspected else 'awaiting_activity',
                    latest_segment_modified_at=_stamp(latest) if latest is not None else None,
                    message='Local segment metadata checked. Recording state is a host report; raw activity was not imported. This does not verify cloud access.')
        item.pop('error', None)
        item['report_stale'] = time.time() - _when(item['reported_at']) > 300
        item['activity_stale'] = latest is None or time.time() - latest > 86400
