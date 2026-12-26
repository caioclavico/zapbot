"""Private real-rehearsal candidate verifier, deliberately no activation.
No file/DB/network/CLI, cannot create authorization. Caller must independently
verify exact protected source receipt, target identity and root plan; actual
recipient identity/keys and scope never fabricated by this module.
"""
import base64
import hashlib
import re
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ed25519
import spool
import recipient_envelope as envelope
import reader
import handoff_receipt as source_receipt
from provision_contract import verify_pair, uuid_text

FORMAT='protected-immutable-source-bank-handoff-v1'
PURPOSE='private-rehearsal-copy-only'
DOMAIN=b'odisseu-protected-rehearsal-handoff-v1\0'
PLAN_FORMAT='private-rehearsal-target-import-plan-v1'
OFF={'migrationAuthority':False,'releaseAuthority':False,'cutoverAuthority':False,'repairAuthority':False,
     'sourceLiveReadAuthority':False,'indexParityPending':True}
BODY_KEYS={'format','purpose','scope','checkpoint','recipientEnvelopeSha256','bootstrapSchemaEdnB64','bootstrapSchemaSha256',
           'indexWitness','senderSha256','recipientSha256',*OFF}
INDEX_FORMAT='odisseu-index-source-order-v1'
INDEX_KEYS={'format','basis','firstT','lastT','firstTx','lastTx','current','history'}
CP_KEYS={'scope_sha256','chunks','last_t','packet_sha256','log_sha256','framed_bytes','transaction_count','reservation_count','reservation_sha256','complete','manifest_sha256'}
MAX_SCHEMA=source_receipt.MAX_SCHEMA
MAX_RECEIPT=source_receipt.MAX_RECEIPT

class Refused(ValueError):pass

def need(ok):
    if not ok:raise Refused('protected-target-handoff-refused')

def canonical(x):return spool.canonical(x)
def sha(x):return hashlib.sha256(x).hexdigest()
def hexsha(x):return spool._hex(x)
def uint(x):return type(x) is int and 0<=x<2**63

def validate_checkpoint(scope,cp):
    need(type(cp) is dict and set(cp)==CP_KEYS and cp['complete'] is True and cp['scope_sha256']==sha(canonical(scope)) and
         all(hexsha(cp[k]) for k in ('scope_sha256','packet_sha256','log_sha256','reservation_sha256','manifest_sha256')) and
         all(uint(cp[k]) and cp[k]>0 for k in ('chunks','last_t','framed_bytes','transaction_count','reservation_count')) and
         cp['last_t']==scope['basis_t'] and cp['chunks']<=spool.MAX_CHUNKS and cp['framed_bytes']<=spool.MAX_TOTAL and
         cp['transaction_count']<=scope['basis_t']-scope['first_t']+1 and cp['chunks']<=cp['transaction_count'] and
         cp['reservation_count']>=cp['chunks']+2 and cp['reservation_count']<=spool.MAX_NONCES)
    return cp


def validate_index(scope,index):
    need(type(index) is dict and set(index)==INDEX_KEYS and index['format']==INDEX_FORMAT and
         all(uint(index[k]) and index[k]>0 for k in ('basis','firstT','lastT','firstTx','lastTx')) and
         index['basis']==index['lastT']==scope['basis_t'] and index['firstT']==scope['first_t'] and index['firstTx']<=index['lastTx'])
    for name in ('current','history'):
        x=index[name];need(type(x) is dict and set(x)=={'format','count','sha256'} and x['format']==INDEX_FORMAT and uint(x['count']) and hexsha(x['sha256']))
    need(index['history']['count']>=index['current']['count'] and index['history']['count']>0)
    return index


def verify_receipt(raw,expected_scope,expected_checkpoint,expected_receipt_sha,recipient_envelope_raw,
                   *,target_identity_sha256,recipient_sha256,sender_raw32,sender_sha256):
    """Pinned exact receipt, typed signature purpose, bootstrap/index witness.
    Scope+checkpoint+receipt hash must be independently fixed by root/source
    operator. Signed receipt authenticates commitments, not operational consent.
    `bootstrap_schema_bytes` returned only to private typed decoder, never print.
    """
    try:
        scope=spool.validate_scope(expected_scope);cp=validate_checkpoint(scope,expected_checkpoint)
        need(type(raw) is bytes and 0<len(raw)<=MAX_RECEIPT and hexsha(expected_receipt_sha) and sha(raw)==expected_receipt_sha)
        doc=spool._json(raw);need(type(doc) is dict and set(doc)=={'body','signature'} and type(doc['body']) is dict and set(doc['body'])==BODY_KEYS)
        b=doc['body'];signature=doc['signature']
        need(type(signature) is str and re.fullmatch(r'[a-f0-9]{128}',signature) and
             b['format']==FORMAT and b['purpose']==PURPOSE and all(b[k] is v for k,v in OFF.items()) and
             canonical(b['scope'])==canonical(scope) and canonical(b['checkpoint'])==canonical(cp) and
             hexsha(target_identity_sha256) and target_identity_sha256==scope['target_identity_sha256'] and
             hexsha(recipient_sha256) and recipient_sha256==scope['recipient_key_id_sha256']==b['recipientSha256'] and
             type(sender_raw32) is bytes and len(sender_raw32)==32 and hexsha(sender_sha256) and sha(sender_raw32)==sender_sha256==b['senderSha256'] and
             type(recipient_envelope_raw) is bytes and 0<len(recipient_envelope_raw)<=envelope.MAX_ENVELOPE and
             sha(recipient_envelope_raw)==b['recipientEnvelopeSha256'])
        # Interoperability with source-owned exact receipt implementation;
        # target additionally pins outer receipt SHA and actual target identity.
        need(canonical(source_receipt.verify(raw,scope,cp,sha(recipient_envelope_raw),sender_raw32,
                                             sender_sha=sender_sha256,recipient_sha=recipient_sha256))==canonical(b))
        s=b['bootstrapSchemaEdnB64'];need(type(s) is str and 0<len(s)<=((MAX_SCHEMA+2)//3)*4 and hexsha(b['bootstrapSchemaSha256']))
        schema=base64.b64decode(s,validate=True);need(0<len(schema)<=MAX_SCHEMA and base64.b64encode(schema).decode('ascii')==s and sha(schema)==b['bootstrapSchemaSha256'])
        schema.decode('utf-8',errors='strict') # typed canonical EDN checked separately in JVM
        index=validate_index(scope,b['indexWitness'])
        return {'purpose':PURPOSE,'scope':scope,'checkpoint':cp,'handoff_sha256':expected_receipt_sha,
                'schema_sha256':b['bootstrapSchemaSha256'],'bootstrap_schema_bytes':schema,'index_witness':index,
                'authority':False,'releaseAuthority':False,'opaquePolicy':'preserve-literal-no-release'}
    except (ValueError,TypeError,KeyError,AttributeError,InvalidSignature,UnicodeError,RecursionError,spool.Refused):
        raise Refused('protected-target-handoff-refused') from None


def verify_plan(plan_raw,expected_plan_sha,provision_evidence_raw,attempt,infrastructure,observations):
    """Pure comparison against independently measured target Native/Client
    identity. Root operator still must check effective containers/storage,
    protected keys/roles, source authorization and user consent separately.
    """
    try:
        need(type(plan_raw) is bytes and 0<len(plan_raw)<=65536 and hexsha(expected_plan_sha) and sha(plan_raw)==expected_plan_sha and uuid_text(attempt))
        plan=spool._json(plan_raw);fields={'format','purpose','attempt','provisionEvidenceSha256','recipientSha256','senderSha256','banks','opaquePolicy','releaseAuthority','migrationAuthority'}
        need(type(plan) is dict and set(plan)==fields and plan['format']==PLAN_FORMAT and plan['purpose']==PURPOSE and plan['attempt']==attempt and
             plan['opaquePolicy']=='preserve-literal-no-release' and plan['releaseAuthority'] is plan['migrationAuthority'] is False and
             type(provision_evidence_raw) is bytes and 0<len(provision_evidence_raw)<=65536 and sha(provision_evidence_raw)==plan['provisionEvidenceSha256'] and
             all(hexsha(plan[k]) for k in ('recipientSha256','senderSha256')) and type(plan['banks']) is dict and set(plan['banks'])=={'core','platform'})
        evidence=spool._json(provision_evidence_raw)
        evidence_keys={'status','project','plan_sha256','public_keys','native_genesis','volume','network_id','postgres_id','transactor_id','peer_id','client_identity_verified','import_authority','release_authority'}
        need(type(evidence) is dict and set(evidence)==evidence_keys and evidence['status']=='PRIVATE_REHEARSAL_NATIVE_GENESIS_VERIFIED_NO_AUTHORITY' and
             hexsha(evidence['plan_sha256']) and all(evidence[k]==infrastructure[k] for k in ('project','volume','network_id','postgres_id','transactor_id','peer_id')) and
             all(evidence[k] is False for k in ('client_identity_verified','import_authority','release_authority')))
        pubs=evidence['public_keys'];need(type(pubs) is dict and set(pubs)=={'attempt','sender_sha256','recipient_raw32_hex','recipient_sha256','ack_raw32_hex','ack_sha256'} and
             pubs['attempt']==attempt and pubs['sender_sha256']==plan['senderSha256'] and pubs['recipient_sha256']==plan['recipientSha256'])
        for role in ('recipient','ack'):
            pub=pubs[role+'_raw32_hex'];need(type(pub) is str and re.fullmatch(r'[a-f0-9]{64}',pub) and sha(bytes.fromhex(pub))==pubs[role+'_sha256'])
        need(set(evidence['native_genesis'])=={'odisseu-rehearsal-core','odisseu-rehearsal-platform'})
        for kind in ('core','platform'):
            need(canonical(evidence['native_genesis']['odisseu-rehearsal-'+kind])==canonical(observations[kind]['native']))
        ids=verify_pair(attempt,infrastructure,observations)
        for kind in ('core','platform'):
            o=observations[kind]['native'];need(type(o['datoms']) is int and o['datoms']==272 and type(o['log_count']) is int and o['log_count']==0)
            b=plan['banks'][kind];need(type(b) is dict and set(b)=={'scope','checkpoint','handoffSha256'} and hexsha(b['handoffSha256']))
            scope=spool.validate_scope(b['scope']);validate_checkpoint(scope,b['checkpoint'])
            need(scope['db_kind']==kind and scope['target_identity_sha256']==ids[kind]['target_identity_sha256'] and scope['recipient_key_id_sha256']==plan['recipientSha256'])
        need(plan['banks']['core']['scope']['export_id']!=plan['banks']['platform']['scope']['export_id'] and
             plan['banks']['core']['scope']['source_identity_sha256']!=plan['banks']['platform']['scope']['source_identity_sha256'])
        return {'plan':plan,'identities':ids,'plan_sha256':expected_plan_sha,'native_targets':{k:{x:v['native'][x] for x in ('name','id','basis','bootstrap_sha256')} for k,v in observations.items()},'authority':False}
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError,spool.Refused):raise Refused('protected-target-plan-refused') from None


def unwrap_verified(receipt,recipient_envelope_raw,recipient_private,sender_raw32,*,recipient_sha256,sender_sha256):
    """Key wrapping is not authorization. Caller must use verified reader and
    explicit root rehearsal admission. Key stays in memory."""
    need(receipt.get('purpose')==PURPOSE and receipt.get('authority') is False)
    return envelope.open_envelope(recipient_envelope_raw,receipt['scope'],receipt['checkpoint'],recipient_private,sender_raw32,
                                  recipient_sha256=recipient_sha256,sender_sha256=sender_sha256)

def iter_rehearsal_frames(spool_root,receipt,key):
    """Use the reviewed read-only reader under one shared lock. Before first
    yield independently check authenticated metadata first/last native tx IDs,
    projected history count and tx/range against the signed source witness.
    Second pass reauthenticates each frame/chunk. A later failure is terminal,
    no completion/import/release receipt. Typed decoder separately verifies
    frame metadata and canonical schema. No plaintext file or DB access.
    """
    need(receipt.get('purpose')==PURPOSE and receipt.get('authority') is False and receipt.get('releaseAuthority') is False)
    scope=receipt['scope'];cp=receipt['checkpoint'];index=validate_index(scope,receipt['index_witness'])
    try:
        with reader._ReadOnly(spool_root,scope,key,cp) as opened:
            inventory=opened.inventory();first=last=None;projected=tx=0
            for meta,frame in opened.pass_frames(inventory):
                if first is None:first=meta
                last=meta;projected+=meta['projectedHistoryCount'];tx+=1
            need(first is not None and last is not None and tx==cp['transaction_count'] and
                 (first['t'],first['txId'],last['t'],last['txId'])==(index['firstT'],index['firstTx'],index['lastT'],index['lastTx']) and
                 projected==index['history']['count'])
            yield from opened.pass_frames(inventory)
    except (reader.Refused,spool.Refused,ValueError,TypeError,KeyError,AttributeError,OSError,RecursionError):
        raise Refused('protected-target-handoff-refused') from None

if __name__=='__main__':raise SystemExit('CODE_ONLY_NO_TARGET_IMPORT_AUTHORITY')
