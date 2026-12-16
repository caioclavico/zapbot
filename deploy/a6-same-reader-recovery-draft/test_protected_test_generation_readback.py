import unittest
from pathlib import Path
import protected_test_generation_readback as p


class Readback(unittest.TestCase):
    def test_closed_signed_inventory_and_stopped_systemd(self):
        g="a"*64
        h="b"*64
        d=p.a.obj(Path(__file__).with_name("guard-disposition.json").read_bytes())["guards"]
        names=set(d)|p.genesis.EXECUTORS|{"launcher"}
        units={k:h for k in p.contracts.UNITS}
        manifest={"generation":g,"files":{k:[h,0o600] for k in names},"openerUnitSha256":h,
                  "openerContract":{"generation":g},
                  "dispatcherContract":{"generation":g,"unit":{"sha256":h}}}
        self.assertEqual(p.expected_inputs(g,p.a.enc(manifest),d,units),manifest)
        with self.assertRaises(ValueError):
            p.expected_inputs(g,p.a.enc(manifest),d|{"guarded/extra.py":"code"},units)
        with self.assertRaises(ValueError):
            p.expected_inputs(g,p.a.enc(manifest|{"files":manifest["files"]|{"a6-root-backup":[h,0o600]}}),d,units)
        unit=p.contracts.OPENER
        raw=(f"LoadState=loaded\nFragmentPath={p.UNIT_DIR/unit}\nNeedDaemonReload=no\n"
             "ActiveState=inactive\nSubState=dead\nMainPID=0\nDropInPaths=\n")
        self.assertEqual(p.parse_show(unit,raw)["MainPID"],"0")
        for changed in (raw.replace("MainPID=0","MainPID=2"),raw.replace("DropInPaths=","DropInPaths=/tmp/x"),
                        raw.replace("NeedDaemonReload=no","NeedDaemonReload=yes"),raw+"MainPID=0\n"):
            with self.assertRaises(ValueError):
                p.parse_show(unit,changed)
