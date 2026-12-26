"""Test runner fixture only: freshly generated synthetic bytes, no external input."""
import hashlib
import os
from pathlib import Path
import struct
import sys
from dataclasses import replace

import manifest as envelope
import import_stream as stream


def sha(b):
    return hashlib.sha256(b).hexdigest()


def main():
    if len(sys.argv) != 2 or os.environ.get('GITHUB_ACTIONS') != 'true':
        raise SystemExit('synthetic CI fixture only')
    root = Path(sys.argv[1]).resolve(strict=True)
    if root.stat().st_mode & 0o777 != 0o700:
        raise SystemExit('private fixture directory required')
    raw = (root / 'source-frames.bin').read_bytes()
    proof = (root / 'source-proof.edn').read_bytes()
    expected = dict(line.split(' ', 1) for line in (root / 'metadata.txt').read_text().splitlines())
    required = {'first-t', 'end-exclusive', 'transaction-count', 'canonical-bytes', 'native-datoms',
                'projected-history-count', 'log-sha256', 'bootstrap-sha256', 'current-sha256', 'history-sha256'}
    if set(expected) != required or int(expected['transaction-count']) != 6 or expected['log-sha256'] != sha(raw):
        raise SystemExit('synthetic metadata refused')
    c = stream.Contract('synthetic-import-'+os.urandom(16).hex(), 'core', sha(b'fresh-local-ci-fixture'),
                        sha(proof), sha(Path(__file__).with_name('export_plan.clj').read_bytes()),
                        expected['bootstrap-sha256'], expected['log-sha256'], expected['current-sha256'],
                        expected['history-sha256'], *[int(expected[k]) for k in ('first-t','end-exclusive','transaction-count',
                                                    'canonical-bytes','native-datoms','projected-history-count')],
                        stream.TARGETS['core'], 'synthetic-rehearsal-isolated', sha(b'ephemeral-ci-sql-target'))
    key = os.urandom(32)
    # Arbitrary byte cuts include a split length header. All chunks authenticated
    # and typed framed bytes verified a second time before dispatch to Clojure.
    offsets = sorted(set([0, 3, 17, *range(1024, len(raw), 1024), len(raw)]))
    bundle = envelope.seal(stream.scope_for(c), tuple(envelope.Chunk(a,b,raw[a:b]) for a,b in zip(offsets, offsets[1:])), key)
    proof_result = stream.verify_envelope(c, bundle.manifest, bundle.chunks.__getitem__, key)
    if proof_result['frameCount'] != 6:
        raise SystemExit('synthetic frame count drift')
    last = bundle.chunks[-1]
    def tampered(i):
        return replace(last,ciphertext=last.ciphertext[:-1]+bytes([last.ciphertext[-1]^1])) if i == len(bundle.chunks)-1 else bundle.chunks[i]
    try:
        next(stream.iter_verified_frames(c,bundle.manifest,tampered,key))
    except stream.Refused:
        pass
    else:
        raise SystemExit('tamper admitted')
    authenticated = b''.join(struct.pack('>q',len(r))+r for r in stream.iter_verified_frames(c,bundle.manifest,bundle.chunks.__getitem__,key))
    if authenticated != raw or len(authenticated) > envelope.MAX_TOTAL_BYTES:
        raise SystemExit('authenticated stream drift')
    # This is solely generated synthetic CI data, not an operational exporter.
    # Record independent expected proof SHA in the test handoff; not a real signature.
    for filename,value in [('authenticated-frames.bin',authenticated),
                           ('envelope-proof.edn',f'{{:format "ci-framed-fixture-only-v1" :proof-sha256 "{sha(proof)}" :stream-sha256 "{sha(raw)}" :target "{c.target_db}"}}'.encode())]:
        fd=os.open(root/filename,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'wb') as out:
            out.write(value);out.flush();os.fsync(out.fileno())
    print('SYNTHETIC_ENCRYPTED_FRAMES_AUTHENTICATED')

if __name__=='__main__':
    main()
