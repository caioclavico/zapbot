"""Read-only host preflight; no registration, credential read, or changes."""
import json
import pathlib
import subprocess

UNITS=("odisseu-a6-window-iam-order-v6.service","odisseu-a6-same-node-opener.service")
ROOT=pathlib.Path("/usr/local/lib/odisseu-a6")
BINDING="same_node_runtime_binding.py"

def get(*args):
    p=subprocess.run(args,capture_output=True,text=True,timeout=6,check=True)
    return p.stdout.strip()

def audit():
    systemd=pathlib.Path("/proc/1/comm").read_text().strip()=="systemd"
    assert systemd
    state=get("/usr/bin/systemctl","show","--value","--property=Version")
    units={n:get("/usr/bin/systemctl","show",n,"--value","--property=LoadState") for n in UNITS}
    previous=(ROOT/"current").exists()
    binding=previous and (ROOT/"current"/BINDING).is_file()
    print(json.dumps({"pid1_systemd":systemd,"systemd_version":state.split()[0],
                      "unit_load_states":units,"previous_generation_present":previous,
                      "same_object_binding_present":binding},sort_keys=True))

if __name__=="__main__":
    audit()
