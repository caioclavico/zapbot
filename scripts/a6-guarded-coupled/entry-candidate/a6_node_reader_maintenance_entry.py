"""Candidate A6 operational entry; no CLI or production backend in this kit.

The trusted host adapter must supply inventory, an independently read release
binding, the effective persistent control mount, and a common lock that excludes
announcement resumption throughout this transaction. Do not pass request data
as host evidence. The only public operation still exposed by the kit is check-only.
"""
from __future__ import annotations

import os
import time

import a6_node_reader_maintenance_admission as admission
import a6_node_reader_maintenance_executor as executor
from a6_node_reader_maintenance_docker import DockerReaderDriver

RELEASE = {
    "version": "0.23.1",
    "TARGET_SHA": "e9403a04715ca3ba6e7c67be638d805b262a6c6a",
    "TARGET_NODE": "sha256:ab675755d5dfdb58c6c8f3fd01f0bec1f746f672b4e15c0b30e13baaf373bbdf",
    "TARGET_JVM": "sha256:310d507bd1b1cfe8d5a7f086824e77ea2517ba2246bd1d42617d59624c70a583",
    "PREVIEW": "9b5dce2f39d36f95b76b0a076919f03a94644318c59301c56dc6c93f7cc157aa",
}
from release_control_guard import CONTROL_ENV, CONTROL, suspended_control
require = admission.require

def checked_origin(host, locked, scope):
    require(locked() is True and host.no_resume_guard() is True,"reader-maintenance-lock-required")
    require(host.openers_guarded() is True,"reader-announcer-routes-unverified")
    require(host.release_evidence()==RELEASE and
            all(scope.get(k)==v for k,v in RELEASE.items() if k!="version"),
            "reader-release-binding-mismatch")
    measured = host.measure_origin()
    require(measured.get("hold") is True and measured.get("scopeSpecSha256")==admission.sha(scope),
            "reader-origin-not-protected")
    # The original verifier signs the origin digest. Bind release, version and effective
    # control content inside that digest without changing its signature domain or policy.
    control = suspended_control(*host.effective_control())
    return {**measured, "runtimeConfigSha256":admission.sha({
        "baseRuntime":measured["runtimeConfigSha256"],"release":RELEASE,"announcerControl":control})}

def run_reader_maintenance(payload, signature, *, host):
    """Root-side callable. The kit does not wire this to sudo or create an authority."""
    require(os.geteuid()==0,"reader-maintenance-root-required")
    with host.official_maintenance_lock() as locked:
        scope = host.scope_spec()
        measure = lambda: checked_origin(host, locked, scope)
        bound = measure()
        effective = suspended_control(*host.effective_control())
        require(measure()==bound,"reader-control-changed")
        def protected():
            require(locked() is True and host.no_resume_guard() is True
                    and host.run_protection() is True
                    and host.openers_guarded() is True
                    and host.release_evidence()==RELEASE
                    and suspended_control(*host.effective_control())==effective,
                    "reader-origin-not-protected")
            return True
        artifact = host.verified_archive()
        class DeferredDriver:
            # Lock, inventory and dedup are direct read-only host queries. Construct
            # the Docker mutation driver only after the executor validates and reserves.
            driver = None
            def locked(self): return locked()
            def measure(self): return measure()
            def registration_exists(self, transaction): return host.registration_exists(transaction)
            def stage(self, transaction, image):
                self.driver = DockerReaderDriver(host.engine, measure=measure, locked=locked,
                    protection=protected, scope=scope, scope_read_verified=host.scope_read_verified,
                    effective_control_guard=protected, registration_exists=host.registration_exists)
                return self.driver.stage(transaction,image)
            def swap(self, *args, **kwargs): return self.driver.swap(*args,**kwargs)
            def observe(self, *args): return self.driver.observe(*args)
            def recover(self, *args): return self.driver.recover(*args)
        driver=DeferredDriver()
        return executor.execute(payload,signature,artifact=artifact,driver=driver,
              journal=executor.Journal(host.journal_root),clock=lambda:time.time_ns()//10**9)

