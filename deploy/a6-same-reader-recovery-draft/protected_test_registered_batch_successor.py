"""Test-only registered batch update boundary.

An initial envelope cannot be bootstrapped by presenting caller bytes as
already installed. A separately reviewed initial activation is required.
"""
import environment_acceptance as a
import protected_test_installed_activation as activation
import protected_test_batch_activation as batch


def install_successor(*, book, existing_generation, existing_object, base, pending, target,
                      review_raw, review_signature, reviewed_inputs, installed, lifecycle):
    """Use the protected adapter; no shell verbs and no unsigned fallback."""
    live=activation.snapshot_for("registered-update",requested_generation=existing_generation,
                                 requested_object=existing_object)
    a.need(a.sha(base)==live["activationSha256"] and
           reviewed_inputs["journal"]==live["journalAnchor"],
           "test-registered-batch-live-envelope-divergent")

    def exact_base():
        return activation.snapshot_for("registered-update",requested_generation=existing_generation,
             requested_object=existing_object)==live and lifecycle.verify_retained_base(live) is True

    return batch.activate_signed_batch(book,base,pending,target,raw=review_raw,signature=review_signature,
          dependencies=reviewed_inputs,read_installed_members=installed.names,read_installed=installed.read,
          verify_base_release=exact_base,verify_candidate_release=lifecycle.verify_installed_candidate,
          stage_reviewed_install=lifecycle.stage_exact_registered_bundle)
