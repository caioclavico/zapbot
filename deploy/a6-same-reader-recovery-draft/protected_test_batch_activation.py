"""Bridge exact signed inventory admission to the pending/ready writer.

No CLI. The protected systemd migration adapter supplies the actual staged
and installed-member readbacks. No operation falls back to the V1 updater.
"""
import environment_acceptance as a
import protected_test_atomic_activation as activation
import protected_test_module_batch_admission as batch


def activate_signed_batch(book, base, pending, target, *, raw, signature, dependencies,
                          read_installed_members, read_installed, verify_base_release,
                          verify_candidate_release, stage_reviewed_install):
    review=batch.read_batch(raw,signature,**dependencies)
    issuer=dependencies["issuer"]
    journal=dependencies["journal"]
    old,_=activation.unpack(base,issuer)
    new,_=activation.unpack(target,issuer)
    a.need((review["baseGeneration"],review["candidateGeneration"],review["transaction"])==
           (old["generation"],new["generation"],new["transaction"]),
           "test-batch-activation-review-envelope-divergent")
    portable=[a.obj(dependencies[k])["implementation"]
              for k in ("base_portable","candidate_portable")]

    def installed_exact(pins):
        return set(read_installed_members())==set(pins) and all(
            a.sha(read_installed(k))==v for k,v in pins.items())

    def base_ready():
        # Recheck under the dispatch lock immediately before reserve/write.
        a.need(batch.read_batch(raw,signature,**dependencies)==review,
               "test-batch-activation-reviewed-bytes-drift")
        return verify_base_release() is True and installed_exact(portable[0])

    def candidate_ready():
        return verify_candidate_release() is True and installed_exact(portable[1])

    return activation.publish(book,base,pending,target,issuer=issuer,
          issuer_sha=dependencies["issuer_sha"],journal=journal,verify_before_begin=base_ready,
          verify_target=candidate_ready,stage_reviewed_install=stage_reviewed_install)
