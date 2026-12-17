# Separate live systemd readbacks

The isolated, unpaired lab ran the three-unit first-install undo and confirmed
all three load states absent, with no active generation or attempt residue.
That is not the update exercise. After selecting the base, the protected
updater ran a distinct review-and-restore transaction and returned
`previous-restored`; full readback compared the generation, 35 records, units
and pointer. A separate reviewed keep transaction returned `committed-kept`
after its full live readback. The successor remained selected in the lab.

No Docker container started at any point in these operations. Neither
recovery proof, WhatsApp pairing, production activation nor deploy is proved
by these readbacks. Prepared signed records and machine data remain private.
