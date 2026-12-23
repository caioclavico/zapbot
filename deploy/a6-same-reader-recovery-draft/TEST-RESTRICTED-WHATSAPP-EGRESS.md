# Live test of temporary WhatsApp-only lab egress

The temporary Google Cloud Network Firewall Policy used exact FQDN objects
for web.whatsapp.com and static.whatsapp.net, TCP port 443 only. Cloud NGFW
programs IPs obtained from VPC DNS for those names: this is not TLS SNI
inspection and does not distinguish unrelated services sharing an allowed
address. Standard host DNS remained on the VPC resolver, with no public DNS
firewall rule. NAT had only the dedicated lab subnet as a source. The VM had
no public IP; existing deny rules remained the fallback. The only temporary
management ingress was scoped IAP SSH, not public SSH.

The stopped-container VM measured a publicly trusted TLS handshake and HTTP
200 from the WhatsApp Web origin, and TLS plus HTTP 404 from the static origin
root (which responds without a specific resource). HTTPS to example.com
timed out with no HTTP response. This demonstrates network policy only, not
WhatsApp pairing, first Node opening or live recovery. The cloud objects and
enforcement ordering are reconciled on exit. No production networks,
permissions, values or machine inventory appear in this source.
