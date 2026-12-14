"""Optional, local custom work site. No setup UI and no connection to a shared directory."""
import html
import json
import os
import secrets
import stat
import tempfile
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from initialize import private_path
from office_store import string, now
from office_profiles import validate_style

TEMPLATE = Path(__file__).resolve().parent/'web/site.html'


def atomically(path, text):
    if path.exists() or path.is_symlink():
        private_path(path, stat.S_ISREG)
    fd, temp = tempfile.mkstemp(prefix='.persona-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(text)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp): os.unlink(temp)


def site_config(office):
    with office.db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='site_publication'").fetchone():
            return None
        row = db.execute('SELECT config FROM site_publication WHERE id=1').fetchone()
        return json.loads(row['config']) if row else None


def site_html(office):
    with office.db() as db:
        row = db.execute('SELECT html FROM site_publication WHERE id=1').fetchone()
        if not row:
            raise ValueError('Build your selected work site first.')
        return row['html']


def render(template_path, *, name, title, selected, coworkers, style, shared=False):
    import re
    if not template_path.is_file() or template_path.stat().st_size > 2_000_000:
        raise ValueError('Choose an HTML template smaller than 2 MB.')
    page = template_path.read_text(encoding='utf-8')
    esc = html.escape
    cards = ''.join(
        '<article class="project"><div class="project-top"><span>%s</span>'
        '<span class="status">%s</span></div><h2>%s</h2><p>%s</p></article>' %
        (esc(p.get('room', '')), esc(p['status'].capitalize()), esc(p['name']), esc(p['outcome']))
        for p in selected)
    links = ''.join(
        '<a class="person" href="%s" target="_blank" rel="noopener noreferrer">'
        '<span class="avatar">%s</span><span><strong>%s</strong><small>%s</small></span>'
        '<span class="visit">View profile</span></a>' %
        (esc(p['url'], quote=True), esc(p['name'][:1].upper()), esc(p['name']), esc(p['role']))
        for p in coworkers)
    intro = style['introduction']
    if shared:
        page = re.sub(r'<!--local-->.*?<!--/local-->', '', page, flags=re.S)
    elif not intro:
        intro = 'A view of my work and the people working alongside me.'
    values = dict(title=esc(title), name=esc(name), introduction=esc(intro),
                  theme=style['theme'], layout=style['layout'],
                  projects=cards or ('<p class="empty">No projects shared.</p>' if shared else
                                     '<p class="empty">Choose the work you want to show with your assistant.</p>'),
                  coworkers=links or '<p class="empty">Add coworkers’ approved profile links with your assistant.</p>',
                  updated=esc(now()[:10]), count=str(len(selected)),
                  project_label='project' if len(selected)==1 else 'projects')
    # Do not interpret template syntax embedded in project titles or display names.
    return re.sub(r'\{\{(\w+)\}\}', lambda m: values.get(m.group(1),m.group(0)), page)


def build(office, project_ids=None, coworkers=None, template=None, *, style=None, add_coworkers=None):
    # The local server reads the committed HTML from the same DB as the records.
    # Configuration and visible site change in a single serialized transaction.
    with office.db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS site_publication (id INTEGER PRIMARY KEY CHECK(id=1), config TEXT NOT NULL, html TEXT NOT NULL, revision INTEGER NOT NULL)')
        db.execute('BEGIN IMMEDIATE')
        saved = db.execute('SELECT config FROM site_publication WHERE id=1').fetchone()
        config = json.loads(saved['config']) if saved else dict(project_ids=[], coworkers=[], template=str(TEMPLATE))
        if project_ids is not None: config['project_ids'] = project_ids
        if coworkers is not None: config['coworkers'] = coworkers
        if add_coworkers is not None:
            current = {person['url']: person for person in config['coworkers']}
            current.update({person['url']: person for person in add_coworkers})
            config['coworkers'] = list(current.values())
        if style is not None:
            validate_style(style)
        config['style'] = validate_style({**config.get('style', {}), **(style or {})})
        if template is not None: config['template'] = str(template.expanduser().resolve())
        if not isinstance(config['project_ids'], list) or not isinstance(config['coworkers'], list) or len(config['coworkers']) > 100:
            raise ValueError('Select projects and at most 100 coworker links.')
        row = db.execute('SELECT revision,data FROM workspace WHERE id=1').fetchone()
        state = {'revision': row['revision']}
        workspace = json.loads(row['data'])
        rows = {p['id']: p for p in workspace['projects']}
        if any(not isinstance(k, str) or k not in rows for k in config['project_ids']):
            raise ValueError('A selected site project no longer exists. Update the site selection.')
        selected = [rows[k] for k in dict.fromkeys(config['project_ids'])]
        coworkers_clean = []
        for person in config['coworkers']:
            if not isinstance(person, dict):
                raise ValueError('Each coworker must be an object with name, role and URL.')
            name = string(person.get('name',''), 'Coworker name', True, 120)
            role = string(person.get('role',''), 'Coworker role', False, 200)
            url = string(person.get('url',''), 'Coworker profile URL', True, 2048)
            parsed = urlsplit(url)
            if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError('Coworker profiles need HTTPS URLs without credentials.')
            coworkers_clean.append(dict(name=name, role=role, url=url))
        config['coworkers'] = coworkers_clean
        page = render(Path(config['template']), name=workspace['profile']['name'] or 'Your name',
                      title=workspace['profile']['office_name'] or 'My work',
                      selected=selected, coworkers=coworkers_clean, style=config['style'])
        db.execute('INSERT OR REPLACE INTO site_publication VALUES(1,?,?,?)', (json.dumps(config), page, state['revision']))
    result = dict(selected_projects=len(selected), coworker_links=len(coworkers_clean),
                  revision=state['revision'], visibility='local only', published=False,
                  excluded=['project notes','next actions','source links','evidence','raw activity','connection settings','credentials'])
    # An optional standalone file is an export, not the site's source of truth.
    # Serialize this projection too, so an older build cannot overwrite a newer export.
    try:
        with office.db() as db:
            db.execute('BEGIN IMMEDIATE')
            latest = db.execute('SELECT html,revision FROM site_publication WHERE id=1').fetchone()
            target = office.home/'site'
            target.mkdir(mode=0o700, exist_ok=True)
            private_path(target, stat.S_ISDIR)
            atomically(target/'index.html', latest['html'])
            result['path'] = str(target/'index.html')
            result['export_revision'] = latest['revision']
    except (OSError, ValueError) as exc:
        result['export_error'] = str(exc)
        result['note'] = 'Local site saved in the database; standalone HTML export failed. Retry site build.'
    return result


def make_server(office, port=8765):
    if not site_config(office):
        raise ValueError('Build your selected work site first with site build.')
    launch_token, session_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_): pass

        def do_GET(self):
            expected = '127.0.0.1:%s' % self.server.server_port
            if self.headers.get('Host') != expected:
                self.send_error(403); return
            request = urlsplit(self.path)
            token = parse_qs(request.query).get('launch', [''])[0]
            if token and secrets.compare_digest(token, launch_token):
                self.send_response(303)
                self.send_header('Set-Cookie', 'persona_site=%s; HttpOnly; SameSite=Strict; Path=/' % session_token)
                self.send_header('Location','/')
                self.send_header('Cache-Control','no-store')
                self.send_header('Referrer-Policy','no-referrer')
                self.end_headers(); return
            try:
                cookies = SimpleCookie(self.headers.get('Cookie',''))
                cookie = cookies.get('persona_site')
                allowed = cookie and secrets.compare_digest(cookie.value, session_token)
            except Exception:
                allowed = False
            if not allowed:
                self.send_error(401, 'Open the site with persona.py site serve on this computer.'); return
            if request.path != '/':
                self.send_error(404); return
            payload = site_html(office).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type','text/html; charset=utf-8')
            self.send_header('Content-Length',str(len(payload)))
            self.send_header('Cache-Control','no-store')
            self.send_header('Referrer-Policy','no-referrer')
            self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            self.send_header('X-Content-Type-Options','nosniff')
            self.end_headers(); self.wfile.write(payload)
    server = ThreadingHTTPServer(('127.0.0.1',port), Handler)
    url = 'http://127.0.0.1:%s' % server.server_port
    server.daemon_threads = True
    server.launch_url = url+'/?launch='+launch_token
    return server


def serve(office, port=8765):
    server = make_server(office, port)
    print('Your local work site is running at http://127.0.0.1:%s. Press Ctrl+C to stop.' % server.server_port, flush=True)
    webbrowser.open(server.launch_url)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()
