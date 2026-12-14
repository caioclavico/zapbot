"""Real Linux PIDFD and SIGTERM; synthetic child, no production profile."""
import json
import subprocess as sp
import sys
import tempfile
from pathlib import Path
from voluntary_shutdown import stop_voluntarily

PROGRAM = """
import signal, sys, time, pathlib
profile=pathlib.Path(sys.argv[1])
def handler(*_):
    (profile.parent / 'term-seen').touch()
    if sys.argv[2] != 'stay':
        time.sleep(float(sys.argv[2]))
        sys.exit(0)
signal.signal(signal.SIGTERM,handler)
print('ready',flush=True)
while not (profile.parent/'finish-test').exists():
    time.sleep(.01)
"""
ID='a'*64
IMAGE='sha256:'+'c'*64

for value,timeout in [('0',2),('.3',2),('stay',.6)]:
    with tempfile.TemporaryDirectory() as d:
        pth=Path(d)/'profile'; pth.write_bytes(b'synthetic cookie and preserved session')
        child=sp.Popen([sys.executable,'-c',PROGRAM,str(pth),value],stdout=sp.PIPE,text=True)
        assert child.stdout.readline().strip()=='ready'
        def row(_):
            x=child.poll()
            return dict(Id=ID, Name='/preserved-node',Image=IMAGE,Config=dict(User='1000:1000'),
              HostConfig=dict(AutoRemove=False,RestartPolicy=dict(Name='no')),
              State=dict(StartedAt='before',Running=x is None,Pid=child.pid if x is None else 0,
                         Status='running' if x is None else 'exited',ExitCode=x or 0))
        def f(**kwargs):
            a=dict(inspect=row,name='preserved-node',container=ID,image=IMAGE,started_at='before',
                   guard=lambda:None,wait_seconds=timeout,process_identity=lambda p,c:(p,c))
            a.update(kwargs)
            return stop_voluntarily(**a)
        try:
            tests=[
              ({'container':'d'*64},'shutdown-original-identity-divergent'),
              ({'name':'other-node'},'shutdown-original-identity-divergent'),
              ({'process_identity':lambda p,c: (_ for _ in ()).throw(ValueError('unbound-process'))},'unbound-process'),
              ({'signal':9},'unexpected keyword argument')]
            for overrides,reason in tests:
                try:f(**overrides)
                except (ValueError,TypeError) as e:assert reason in str(e),str(e)
                else:raise AssertionError('unexpected object or signal admitted')
            assert not (Path(d)/'term-seen').exists() and child.poll() is None
            if value=='stay':
                try:f()
                except ValueError as e:assert str(e)=='shutdown-original-voluntary-timeout-no-escalation'
                else:raise AssertionError('timeout not enforced')
                assert child.poll() is None
            else:
                result=f()
                assert result['voluntary'] and result['exitCode']==0
                if value=='.3':assert result['elapsedMs']>=280
            assert (Path(d)/'term-seen').exists()
            assert pth.read_bytes()==b'synthetic cookie and preserved session'
            print(json.dumps(dict(scenario=value,profileUnchanged=True,signals=['SIGTERM'],
                                   sourceContinuedAfterDeadline=value=='stay',wrongIdentitiesRefused=True)),flush=True)
        finally:
            (Path(d)/'finish-test').touch()
            assert child.wait(timeout=5)==0
