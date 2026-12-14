"""Bounded, opt-in source reads. Only normalized evidence reaches the review queue."""
import hashlib
import json
import os
import re
from datetime import datetime, timezone, timedelta
from urllib.parse import quote, urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler

GRAPH = 'https://graph.microsoft.com/v1.0'
GITHUB = 'https://api.github.com'
SOURCES = {'email','calendar','teams','files','sharepoint','dev'}


class DirectOnly(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, token):
    if not token:
        raise ValueError('Missing source token in the environment.')
    req = Request(url, headers={'Authorization':'Bearer '+token, 'Accept':'application/json'})
    try:
        with build_opener(DirectOnly()).open(req, timeout=20) as res:
            raw = res.read(4000001)
            more = 'rel="next"' in res.headers.get('Link','')
    except OSError:
        raise ValueError('Source request failed. Check the selected scope and sign-in.') from None
    if len(raw)>4000000:
        raise ValueError('Source response too large. Narrow the selection.')
    return json.loads(raw), more


def part(spec, key):
    value = spec.get(key)
    if not isinstance(value,str) or not value or len(value)>300 or value in ('.','..') or re.search(r'[/\\?#\x00-\x20]',value):
        raise ValueError('Choose a specific '+key)
    return quote(value, safe='')


def endpoint(spec, now):
    source = spec['source']
    limit = spec.get('limit',20)
    if type(limit) is not int or not 1<=limit<=50:
        raise ValueError('Choose 1 to 50 items per feed.')
    query = {'$top':limit}
    if source=='email':
        path = '/me/mailFolders/'+part(spec,'folder')+'/messages'
        query.update({'$select':'id,subject,webLink,receivedDateTime', '$orderby':'receivedDateTime desc'})
    elif source=='calendar':
        path = '/me/calendars/'+part(spec,'calendar')+'/calendarView'
        query.update({'startDateTime':now.isoformat(),'endDateTime':(now+timedelta(days=7)).isoformat(),
                      '$select':'id,subject,webLink,start,lastModifiedDateTime'})
    elif source=='teams':
        path = '/teams/'+part(spec,'team')+'/channels/'+part(spec,'channel')+'/messages'
    elif source in ('sharepoint','files'):
        path = '/drives/'+part(spec,'drive')+'/items/'+part(spec,'folder')+'/children'
        query['$select']='id,name,webUrl,lastModifiedDateTime'
    elif source=='dev':
        path = '/repos/'+part(spec,'owner')+'/'+part(spec,'repo')+'/issues'
        return GITHUB+path+'?'+urlencode(dict(per_page=limit,sort='updated',state='all'))
    else:
        raise ValueError('Unsupported source.')
    return GRAPH+path+'?'+urlencode(query)


def collect(office, specs, fetch=request):
    from work_engine import run
    if not isinstance(specs,list) or not 1<=len(specs)<=20:
        raise ValueError('Select 1 to 20 feeds.')
    config = run(office,'status',{})
    now = datetime.now(timezone.utc).replace(microsecond=0)
    requests = []
    for spec in specs:
        if not isinstance(spec,dict) or spec.get('source') not in SOURCES:
            raise ValueError('Invalid feed.')
        source,room = spec['source'],spec.get('room')
        if room not in config['sources'].get(source,[]):
            raise ValueError('Enable this source and room before reading.')
        if spec.get('project_id') and not any(p['id']==spec['project_id'] and p['room']==room for p in office.state()['workspace']['projects']):
            raise ValueError('Select a project within the approved room.')
        requests.append((spec,endpoint(spec,now)))
    batches=[]
    for spec,url in requests:
        source = spec['source']
        raw, more = fetch(url,os.getenv('PERSONA_GITHUB_TOKEN' if source=='dev' else 'PERSONA_GRAPH_TOKEN'))
        rows = raw if source=='dev' else raw.get('value')
        if not isinstance(rows,list): raise ValueError('Invalid provider response.')
        if isinstance(raw,dict): more = more or bool(raw.get('@odata.nextLink'))
        events=[]
        for row in rows[:spec.get('limit',20)]:
            if not isinstance(row,dict) or not row.get('id'): raise ValueError('Invalid source item.')
            label = row.get('subject') or row.get('name') or row.get('title') or row.get('summary')
            if not label: label = source+' item '+str(row['id'])
            stamp = row.get('lastModifiedDateTime') or row.get('updated_at') or row.get('receivedDateTime') or ''
            identity = [url.split('?')[0],row['id'],stamp,spec['room']]
            key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
            evidence = url.split('?')[0]+'#'+quote(str(row['id']),safe='')+' '+stamp
            link = row.get('webLink') or row.get('webUrl') or row.get('html_url')
            if isinstance(link,str) and link.startswith('https://') and '?' not in link and '@' not in link:
                evidence=link+' '+stamp
            event=dict(source=source,room=spec['room'],id=key,kind='progress',
                       summary=str(label).strip()[:500],evidence=evidence.strip())
            if spec.get('project_id'): event['project_id']=spec['project_id']
            events.append(event)
        batches.append(dict(source=source,truncated=bool(more or len(rows)>len(events)),
                            result=run(office,'discover',dict(events=events)) if events else dict(added=0,duplicates=0,ids=[])))
    return dict(feeds=batches,automatic_acceptance=False)
