# Read-only snapshot operation wait

Run the operator observer with an already acknowledged attempt, origin and operation
on private stdin. It describes exactly those resources, checks their identifiers and
source, waits only while pending, and stops at the configured polling deadline. The
default interval is 5 seconds and the default polling budget is 12 minutes. Individual
requests are also bounded. The observer never creates or re-submits a snapshot, changes
IAM, writes the operation seal, or authorizes restoration or deployment.

DONE/READY is a cloud status only. The installed window still enforces its unchanged
cold journal, live voluntary shutdown witness, and the isolated validation requirements.
If the source has already resumed, a successful upload does not authorize writing a
seal by hand or bypassing those requirements.

The focused tests run in Docker with simulated provider responses and clock; a live
operator read can exercise the same observer without changing the VM package.
