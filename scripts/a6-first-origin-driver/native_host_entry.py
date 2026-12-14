"""Candidate dispatch adapter. Factory/enrollment and installation are separate.

Only the protected root launcher may construct the native Docker adapter, archive
catalog, mount verifier and scope reader. Callers pass the signed bytes only.
"""
import os
import time

from execute_admission import Journal, operator_verify
from first_origin_admission import execute
from first_origin_backend import Backend
from official_observations import OfficialRuntimeHealth, official_hold

def run_from_enrolled_root(raw,signature,*,pins,archive_verifier,runtime_bindings,
                           verify_topology,scope_attest,api):
    if os.geteuid()!=0:
        raise ValueError("first-origin-root-entry-required")
    def hold():
        return official_hold()
    health=OfficialRuntimeHealth(api=api,bindings=runtime_bindings,scope_attest=scope_attest,
                                 verify_topology=verify_topology,hold=hold)
    backend=Backend(api=api,pins=pins,hold=hold,archives=archive_verifier,runtime_bindings=runtime_bindings,
                    verify_topology=verify_topology,health=health)
    journal=Journal("/var/lib/odisseu-a6/first-origin-journal")
    return execute(raw,signature,pins=pins,clock=lambda:int(time.time()),verify=operator_verify,
                   backend=backend,journal=journal)
