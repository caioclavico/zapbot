"""Post-window receipt to the trusted Node ingress; never sends directly."""
from __future__ import annotations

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
STEPS = ['authorization','preflight','images','node_maintenance','jvm_drain','quiescence',
         'stop_jvm','exclusive','backup','manifest','restore_isolated','update_jvm',
         'validate_jvm','update_node','validate_whatsapp','v3_release_gate','resume',
         'confirm_open','validate_game']
EXACT = {'windowId','imageSha','expectedPreview','approvalMessageId','announcement'}

def _approved(window, sha):
    if CONFIG.resolve() != CONFIG:
        raise ValueError('untrusted_approval_path')
    for item in (CONFIG,*CONFIG.parents):
        s=item.lstat()
        if s.st_uid!=0 or s.st_mode&0o022:
            raise ValueError('untrusted_approval_path')
    fd=os.open(CONFIG, os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as stream:
        s=os.fstat(stream.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or s.st_mode&0o022 or s.st_size>10000:
            raise ValueError('untrusted_approval')
        v=json.loads(stream.read(10001))
    if (set(v)!=EXACT or v['windowId']!=window or v['imageSha']!=sha or
        not re.fullmatch('[a-f0-9]{64}',v['expectedPreview']) or
        not v['approvalMessageId'] or v['announcement'].get('chatId')!='all-active-groups'):
        raise ValueError('wrong_approval')
    return v

def post_confirmed(report, env, state, prefix, hold, *, process=subprocess.run):
    if (report.get('deployComplete') is not True or report.get('hold')!='true'
        or report.get('blocked')!=[] or report.get('next') is not None
        or report.get('datomicRestored') is not False or report.get('steps')!=STEPS):
        return 'announcement-receipt-pending'
    window,sha=env['A6_WINDOW_ID'],env['A6_IMAGE_SHA']
    conf=_approved(window,sha)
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
        queued=process([*prefix,'exec','-i',node,'node','/app/scripts/lib/release-intent-ingress.cjs'],
                       input=json.dumps(body),check=False,capture_output=True,text=True,timeout=30)
        if queued.returncode:return 'announcement-ingress-pending'
        status=json.loads(queued.stdout).get('status')
        return status if status in ('announcement-queued','announcement-already-queued') else 'announcement-ingress-pending'
