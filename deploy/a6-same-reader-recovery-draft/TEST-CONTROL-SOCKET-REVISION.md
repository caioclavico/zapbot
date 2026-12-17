# Registered isolated socket identity correction

The complete channel audit found full-stat comparisons at the dispatcher
control socket, in the bootstrap broker, and immediately around native
descriptor delivery. They now use stable filesystem identity: device, inode,
mode/type, owner, link count, and nanosecond change/modify timestamps. Access
time alone is not identity. File readers already use stable identity; the
sealed opener, socket retirement path, live kernel inode, attempt, host and
peer-credential checks remain intact.

A separate signed transaction selects only these three package changes. It
pins the previously committed predecessor, same enrolled stopped object,
exact active tree, new candidate credentials and separately reviewed update
inputs. It archives the previous control entry and expired inputs only if
the old ticket is authentic, no first/opening nonce appears in the protected
book, no service/process holds the control pathname, and Docker proves the
object never started. The uncertain request is not retransmitted. The
registration uses the existing protected transactional updater and preserves
previous generations. The retained 37 guard-code members, three executors and
launcher were not changed. No private capsule, signature or target value
appears in this commit.

In the isolated VM the registration returned committed-kept after live
systemd readback. This is not a pairing, native recovery or production proof.
