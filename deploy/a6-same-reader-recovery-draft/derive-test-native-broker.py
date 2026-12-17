"""Change precisely the broker pathname of the lab-only OCI build."""
import sys
from pathlib import Path

OLD=b'"/run/odisseu-release-scope-reader/handoff.sock"'
NEW=b'"/run/odisseu-test-handoff/handoff.sock"'
ANNOUNCEMENT=b'"/run/odisseu-release-scope-reader/announcement-scope.sock"'

def derive(source):
    if source.count(OLD)!=1 or source.count(ANNOUNCEMENT)!=1 or NEW in source:
        raise ValueError("test-native-broker-source-anchors-divergent")
    modified=source.replace(OLD,NEW)
    if modified.replace(NEW,OLD)!=source:
        raise ValueError("test-native-broker-other-source-drift")
    return modified

if __name__=="__main__":
    orig,target=map(Path,sys.argv[1:])
    with target.open("xb") as f:
        f.write(derive(orig.read_bytes()))
