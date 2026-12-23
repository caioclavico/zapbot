# A6 snapshot review kit v1

Source checkpoint for the reviewed production generation, before official-window wiring.
At commit `53dbee59c94bfdc01d56565c597f5676967707d3`, the eight helper sources in `scripts/` and the installer sources here are the exact reviewed bytes. Use that commit for the v1 checkpoint, not later helper revisions.
`MANIFEST.json` pins every member of the original archive. `verified-inventory.json` records the archive and evidence hashes and inherited guard counts.

The production-specific base inventory, catalog review, and one-time registration authorization are not public source. Obtain those through the protected release process. This folder is not an authorization or an installable tar. The reviewed checkpoint alone does not open a maintenance window or authorize a deployment.
