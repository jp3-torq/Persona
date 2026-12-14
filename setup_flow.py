"""Resumable conversational setup. No web UI or inferred account connection."""
import hashlib
import json
from office_store import Conflict, now, string
from connections import Connections
from dot_cloud import status as dot_status
from work_site import site_config

ORDER = ('sharepoint','identity','jobs','projects','sources','computer_history','dot','site','coworkers')
GUIDANCE = {
    'identity': dict(question='What should I call you, what do you do, and what should Persona help you keep track of?',
                     why='Use your answers to shape the private system.', command='save', fields=['profile.name','profile.role','profile.goal']),
    'jobs': dict(question='What jobs or recurring roles do you have? For each, what are you responsible for and what does good work look like?',
                 why='Separate ongoing responsibilities from bounded projects.', command='job add/update', fields=['title','organization','responsibilities','success']),
    'projects': dict(question='Which projects should Persona manage? What outcome and next action belong to each?',
                     why='Reuse existing projects and keep their status grounded in evidence.', command='project add/update', fields=['name','job_id','room','outcome','status','owner','next_action','due','links']),
    'sharepoint': dict(question='Which private SharePoint or OneDrive folder should hold your Persona workspace for you and Dot?',
                       why='Your assistant saves Persona.json here and verifies it through the cloud connector. Choose defer for local-only setup.', command='cloud pull or cloud push --room ROOM (or cloud prepare then verify via host)',
                       alternatives=['existing assistant cloud connector','direct Microsoft sign-in','local synced copy','not now'],
                       prerequisite='Verify the actual scoped workspace by cloud readback. A folder listing alone is insufficient.'),
    'sources': dict(question='Which sources should propose work, and which rooms may each use?',
                    why='Enable only approved rooms. A configured source still needs a successful read.',
                    command='work configure',fields=['sources','interval_seconds']),
    'computer_history': dict(question='Would you like relevant Computer History context? If so, let the assistant check its status without changing recording settings.',
                             why='Use selected activity as leads, not proof of completed work.', command='connections computer_history connect',
                             prerequisite='Fresh desktop plugin status and matching accessible metadata. No raw activity is copied.'),
    'dot': dict(question='Which selected projects should your Dot read through the cloud SharePoint folder?',
                why='Give Dot a narrow cloud handoff, then verify the returned receipt.', command='dot prepare --project ID --cloud-folder HTTPS_URL',
                prerequisite='Upload the scoped brief to the selected cloud folder, read it back, bind-cloud, and receive Dot’s receipt. No Mac access.'),
    'site': dict(question='What should your custom work site be called, and which projects should it show?',
                 why='Your site is a selected view of your work; private notes and credentials stay out.', command='site build --project ID',
                 prerequisite='Save profile.office_name and select projects. The default site stays local.'),
    'coworkers': dict(question='Which coworkers’ shared profile links would you like on your site, or would you prefer to add them later?',
                      why='Open coworkers’ own work sites without assuming directory access or tracking their activity.', command='site build --coworkers FILE',
                      prerequisite='Explicitly supplied HTTPS profile links. No employee discovery is performed.')
}


def ensure(db):
    db.execute('CREATE TABLE IF NOT EXISTS setup_progress (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, data TEXT NOT NULL)')
    db.execute('INSERT OR IGNORE INTO setup_progress VALUES(1,0,?)',(json.dumps({'decisions':{},'reviewed_token':None,'reviewed_at':None}),))


def load(office):
    with office.db() as db:
        ensure(db)
        row=db.execute('SELECT * FROM setup_progress WHERE id=1').fetchone()
        return row['revision'], json.loads(row['data'])


def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def status(office):
    progress_revision, progress=load(office)
    state=office.state(); workspace=state['workspace']; profile=workspace['profile']
    connections=Connections(office.home).public_status()
    dot=dot_status(office); config=site_config(office)
    import cloud_workspace
    cloud = cloud_workspace.status(office)
    from work_engine import run
    grants = run(office,'status',{})['sources']
    workspace_verified = cloud.get('verified') and cloud.get('transport') in ('graph','host')
    if cloud.get('transport')=='host':
        current_folder = connections['sharepoint'].get('folder_url','').rstrip('/')
        workspace_verified = workspace_verified and bool(current_folder) and cloud.get('destination')=='host:'+current_folder
    readiness={
        'identity':all(profile[k] for k in ('name','role','goal')),
        'jobs':bool(workspace['jobs']) and all(j['responsibilities'] and j['success'] for j in workspace['jobs']),
        'projects':bool(workspace['projects']) and all(p['outcome'] and (p['next_action'] or p['status'] in ('done','archived')) for p in workspace['projects']),
        'sharepoint': bool(workspace_verified and not cloud.get('dirty')),
        'sources': bool(grants),
        'computer_history': connections['computer_history']['status']=='local_metadata_verified' and not connections['computer_history'].get('report_stale',True),
        'dot':dot['status']=='handoff_returned',
        'site':bool(profile['office_name']) and bool(config),
        'coworkers':bool(config and config.get('coworkers')),
    }
    checks=[]
    for step in ORDER:
        decision=progress['decisions'].get(step)
        # A deferral never erases factual verification or declares a connection.
        disposition='satisfied' if readiness[step] else 'deferred' if decision else 'pending'
        checks.append(dict(step=step,status=disposition,verified=bool(readiness[step] and step!='sources'),decision=decision,**GUIDANCE[step]))
    missing=[c for c in checks if c['status']=='pending']
    evidence={k:{field:v for field,v in entry.items() if field not in ('verification_age_seconds','user_code','verification_uri','interval')}
              for k,entry in connections.items()}
    fingerprint=dict(workspace={k:v for k,v in workspace.items() if k not in ('setup_step','setup_complete')},
                     sources=grants,cloud=cloud,connections=evidence,dot=dot,site=config,decisions=progress['decisions'])
    token=_digest(fingerprint)
    reviewed=not missing and progress.get('reviewed_token')==token
    return dict(setup_revision=progress_revision,workspace_revision=state['revision'],
                state='reviewed' if reviewed else 'in_progress' if missing else 'ready_for_readback',
                checks=checks,next_question=missing[0] if missing else dict(step='review',question='Does this saved configuration match how you want Persona to work?',command='setup-flow finish --review-token TOKEN'),
                review_token=token,reviewed_at=progress.get('reviewed_at') if reviewed else None,
                deferred=[c['step'] for c in checks if c['status']=='deferred'],
                all_connections_checked=all(readiness[k] for k in ('sharepoint','computer_history','dot')),
                sources=grants,cloud=cloud,connections=connections,dot=dot,site=config,
                note='Reviewing setup is not proof that deferred integrations work. No background monitoring or publication is enabled.')


def decide(office, step, decision, reason, revision):
    if step not in ORDER or step=='identity' or decision not in ('defer','revisit'):
        raise ValueError('Choose a non-identity setup step and defer or revisit.')
    if type(revision) is not int: raise ValueError('Use the current setup revision.')
    if decision=='defer': reason=string(reason,'Reason for deferring',True,1000)
    with office.db() as db:
        ensure(db)
    with office.db() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT * FROM setup_progress WHERE id=1').fetchone()
        if row['revision']!=revision: raise Conflict('Setup changed. Read setup-flow status before deciding.')
        data=json.loads(row['data'])
        if decision=='defer': data['decisions'][step]=dict(reason=reason,at=now())
        else:data['decisions'].pop(step,None)
        data.update(reviewed_token=None,reviewed_at=None)
        db.execute('UPDATE setup_progress SET revision=revision+1,data=? WHERE id=1',(json.dumps(data),))
    return status(office)


def finish(office, token, revision):
    current=status(office)
    if current['state']=='in_progress':raise ValueError('Resolve or explicitly defer the remaining setup steps first.')
    if token!=current['review_token']:raise Conflict('The setup summary changed. Read it back again before finishing.')
    with office.db() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT * FROM setup_progress WHERE id=1').fetchone()
        workspace=db.execute('SELECT revision FROM workspace WHERE id=1').fetchone()
        if type(revision) is not int or row['revision']!=revision or workspace['revision']!=current['workspace_revision']:
            raise Conflict('Setup changed. Read the latest summary again.')
        data=json.loads(row['data']);data.update(reviewed_token=token,reviewed_at=now())
        db.execute('UPDATE setup_progress SET revision=revision+1,data=? WHERE id=1',(json.dumps(data),))
    return status(office)
