"""Post-window receipt to the trusted Node ingress; never sends directly."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess

from a6_admin_backup_client import post_v3
from a6_maintenance_ops import jvm_health, node_status
from a6_post_v3_backup import digest
from a6_window_journal import WindowLock, load

CONFIG = Path('/etc/odisseu-web-deploy/release/approved-announcement.json')
PANEL_CONFIG = Path('/etc/odisseu-web-deploy/release/panel-approved-announcement.json')
STEPS = ['authorization','preflight','images','node_maintenance','jvm_drain','quiescence',
         'stop_jvm','exclusive','backup','manifest','restore_isolated','update_jvm',
         'validate_jvm','update_node','validate_whatsapp','v3_release_gate','resume',
         'confirm_open','validate_game']
EXACT = {'windowId','imageSha','expectedPreview','approvalMessageId','announcement'}

def _trusted_config(config, limit):
    if config.resolve() != config:
        raise ValueError('untrusted_approval_path')
    for item in (config,*config.parents):
        s=item.lstat()
        if s.st_uid!=0 or s.st_mode&0o022:
            raise ValueError('untrusted_approval_path')
    fd=os.open(config, os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as stream:
        s=os.fstat(stream.fileno())
        if (not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or s.st_mode&0o022 or s.st_size>limit
            or (config==PANEL_CONFIG and s.st_mode&0o007)):
            raise ValueError('untrusted_approval')
        raw=stream.read(limit+1)
    if len(raw)>limit:
        raise ValueError("untrusted_approval")
    def unique(pairs):
        values=dict(pairs)
        if len(values)!=len(pairs): raise ValueError("untrusted_approval")
        return values
    return json.loads(raw,object_pairs_hook=unique)

def _approved(window, sha):
    v=_trusted_config(CONFIG,10000)
    if (set(v)!=EXACT or v['windowId']!=window or v['imageSha']!=sha or
        not re.fullmatch('[a-f0-9]{64}',v['expectedPreview']) or
        not v['approvalMessageId'] or v['announcement'].get('chatId')!='all-active-groups'):
        raise ValueError('wrong_approval')
    return v

def approved_panel(window, sha, preview, *, panel_path=PANEL_CONFIG):
    """Load private root-enrolled text and recipient scope; no group IDs are returned to the panel."""
    v=_trusted_config(Path(panel_path),24000)
    keys={'imageSha','expectedPreview','approvalMessageId','announcement','groups'}
    if (type(v) is not dict or set(v)!=keys or v['imageSha']!=sha or v['expectedPreview']!=preview
        or not re.fullmatch(r'[a-f0-9]{40}',sha)
        or not re.fullmatch(r'(?:gha-[1-9][0-9]{0,19}|odisseu-[a-z0-9-]{3,55})',window)
        or not re.fullmatch(r'[a-f0-9]{64}',preview)
        or type(v['approvalMessageId']) is not str or not 1<=len(v['approvalMessageId'].strip())<=200):
        raise ValueError('announcement_approval_mismatch')
    message=v['announcement']
    if type(message) is not dict or set(message)!={'chatId','release'} or message['chatId']!='all-active-groups':
        raise ValueError('announcement_approval_invalid')
    release=message['release']
    if type(release) is not dict or set(release)!={'version','approvedText','contentHash'}:
        raise ValueError('announcement_approval_invalid')
    version,text,content=(release[k] for k in ('version','approvedText','contentHash'))
    if (type(version) is not str or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',version)
        or type(text) is not str or not text.strip() or len(text.encode())>4096
        or re.search(r'[\x00-\x09\x0b-\x1f\x7f]',text)
        or hashlib.sha256(text.encode()).hexdigest()!=content):
        raise ValueError('announcement_text_invalid')
    canonical=json.dumps([message['chatId'],version,content,text],ensure_ascii=False,separators=(',',':')).encode()
    if hashlib.sha256(canonical).hexdigest()!=preview:
        raise ValueError('announcement_preview_invalid')
    groups=v['groups']
    if (type(groups) is not list or not 1<=len(groups)<=300
        or any(type(g) is not str or not re.fullmatch(r'[0-9]{5,24}(?:-[0-9]{5,24})?@g\.us',g) for g in groups)
        or len(set(groups))!=len(groups) or len(json.dumps(groups,separators=(',',':'))) > 8400):
        raise ValueError('announcement_scope_invalid')
    return {k:v[k] for k in ('imageSha','expectedPreview','approvalMessageId','announcement')} | {
        'windowId':window,'batchScope':version+'|'+content+'|'+','.join(groups),'groups':groups}


def post_confirmed(report, env, state, prefix, hold, *, process=subprocess.run, panel_approval=None):
    if (report.get('deployComplete') is not True or report.get('hold')!='true'
        or report.get('blocked')!=[] or report.get('next') is not None
        or report.get('datomicRestored') is not False or report.get('steps')!=STEPS):
        return 'announcement-receipt-pending'
    window,sha=env['A6_WINDOW_ID'],env['A6_IMAGE_SHA']
    conf=_approved(window,sha) if panel_approval is None else approved_panel(window,sha,panel_approval['expectedPreview'])
    if panel_approval is not None and conf!=panel_approval:
        return 'announcement-approval-changed'
    dst=env['A6_BACKUP_DESTINATION']
    state=Path(state).expanduser()
    def run(args):
        return process(args,check=False,text=True,capture_output=True,timeout=45)
    def get(*args):
        result=run([*prefix,*args])
        if result.returncode or len(result.stdout)>1_000_000: raise ValueError('live_probe_failed')
        return result.stdout
    with WindowLock(state):
        journal=load(state)
        if (not journal or journal.get('windowId')!=window or journal.get('deployComplete') is not True
            or journal.get('holdRestored') is not True or journal.get('steps')!=STEPS
            or journal.get('pending') is not None or journal.get('blocked')!=[] or
            journal.get('lastCompleted')!='validate_game' or hold.read()!='true'):
            return 'announcement-journal-pending'
        proof=post_v3(dst,'status')
        plan=journal.get('postV3',{}).get('plan')
        if (not isinstance(plan,dict) or digest(plan)!=proof.get('planSha256') or
            proof.get('rollbackV3Aware') is not True or proof.get('windowId')!=window
            or proof.get('imageSha')!=sha or proof.get('restoreManifestSha256')!=proof.get('manifestSha256')):
            return 'announcement-backup-pending'
        live={'imageSha':sha}
        for service in ('jvm','node'):
            name='odisseu-a6-'+service
            row,older=json.loads(get('inspect',name,name+'-previous'))
            if (row['Name']!='/'+name or older['Name']!='/'+name+'-previous'
                or row['Image']!=plan[service+'Digest'] or
                older['Image']!=plan['rollback'+service.capitalize()+'Digest'] or
                older['State']['Status']!='exited' or row['State'].get('Health',{}).get('Status')!='healthy'):
                return 'announcement-live-version-pending'
            live[service+'Digest']=row['Image']
            live['rollback'+service.capitalize()+'Digest']=older['Image']
            if service=='node':
                selected={}
                for item in row['Config'].get('Env') or []:
                    k,_,v=item.partition('=')
                    if k in {'RELEASE_ANNOUNCER_ENABLED','RELEASE_ANNOUNCEMENT_GROUP_BATCH',
                             'RELEASE_ANNOUNCEMENT_WINDOW_ID','RELEASE_ANNOUNCEMENT_IMAGE_SHA'}:
                        if k in selected:return 'announcement-live-config-pending'
                        selected[k]=v
                if selected!={'RELEASE_ANNOUNCER_ENABLED':'true','RELEASE_ANNOUNCEMENT_GROUP_BATCH':'true',
                              'RELEASE_ANNOUNCEMENT_WINDOW_ID':window,'RELEASE_ANNOUNCEMENT_IMAGE_SHA':sha}:
                    return 'announcement-live-config-pending'
                node=row['Id']
        if jvm_health(run,prefix).get('phase')!='open' or node_status(run,prefix).get('phase')!='open':
            return 'announcement-live-not-open'
        health=json.loads(get('exec',node,'node','/app/scripts/healthcheck.js'))
        if health.get('whatsapp')!='READY': return 'announcement-whatsapp-not-ready'
        version=get('exec',node,'node','-p','require("/app/package.json").version').strip()
        if hold.read()!='true' or load(state)!=journal:return 'announcement-journal-changed'
        live.update(version=version,ready=True,whatsapp='READY',maintenance='open',
                    announcementEnabled=True,groupBatch=True)
        body={'plan':plan,'report':{k:report[k] for k in ('deployComplete','hold','blocked','next','datomicRestored','steps')},
              'journal':{k:journal[k] for k in ('binding','windowId','deployComplete','holdRestored','blocked','pending','lastCompleted','steps')},
              'live':live,'observedHold':'true',
              'backup':{'windowId':window,'verified':True,'isolatedRestore':True,'rollbackReady':True,
                        'manifestSha256':proof['manifestSha256']},
              **{k:conf[k] for k in ('expectedPreview','approvalMessageId','announcement')}}
        if panel_approval is not None:
            body['approvedGroupIds']=conf['groups']
        payload=json.dumps(body,ensure_ascii=False,separators=(',',':'))
        if len(payload.encode())>16384:
            return 'announcement-ingress-pending'
        queued=process([*prefix,'exec','-i',node,'node','/app/scripts/lib/release-intent-ingress.cjs'],
                       input=payload,check=False,capture_output=True,text=True,timeout=30)
        if queued.returncode:return 'announcement-ingress-pending'
        status=json.loads(queued.stdout).get('status')
        return status if status in ('announcement-queued','announcement-already-queued') else 'announcement-ingress-pending'
