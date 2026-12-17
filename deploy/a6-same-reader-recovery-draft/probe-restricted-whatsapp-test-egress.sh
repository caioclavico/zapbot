#!/bin/bash
set -Eeuo pipefail
export PATH=/opt/homebrew/bin:$PATH
umask 077
p="$1"; n="$2"; z="$3"; state="$4"
[[ "$n" =~ ^odisseu-same-node-lab-[0-9]+$ && "$z" =~ ^[a-z]+-[a-z0-9]+-[a-z]$ ]]
rg=${z%-*}; net="$n-net"; subnet="$n-subnet"; router="$n-wa-probe-r"; nat="$n-wa-probe-n"
policy="$n-wa-probe-p"; association="$n-wa-probe-a"; iap="$n-wa-probe-iap"
order=AFTER_CLASSIC_FIREWALL
phase=admission
own_router=no; own_policy=no; own_assoc=no; own_nat=no; own_iap=no; own_order=no; started=no
g() { gcloud --quiet compute "$@" --project="$p"; }
ssh_lab() { g ssh "$n" --zone="$z" --tunnel-through-iap --ssh-flag=-oBatchMode=yes --ssh-flag=-oStrictHostKeyChecking=yes --ssh-flag=-oConnectTimeout=8 --command "$1"; }
mark() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" >>"$state"; }
deleted() { if "$@" 2>&1 | grep -qiE 'was not found|not found|does not exist'; then return 0; else return 1; fi; }
cleanup() {
  rc=$?; trap - EXIT INT TERM HUP; set +e
  echo "route-stage=$phase rc=$rc"
  # Remove the exceptional egress before ever removing or relaxing the deny-all posture.
  if [[ "$own_order" == yes ]]; then g networks update "$net" --network-firewall-policy-enforcement-order="$order" >/dev/null; fi
  if [[ "$own_assoc" == yes ]]; then g network-firewall-policies associations delete --firewall-policy="$policy" --name="$association" --global-firewall-policy >/dev/null; fi
  if [[ "$own_policy" == yes ]]; then g network-firewall-policies delete "$policy" --global >/dev/null; fi
  if [[ "$own_nat" == yes ]]; then g routers nats delete "$nat" --router="$router" --region="$rg" >/dev/null; fi
  if [[ "$own_router" == yes ]]; then g routers delete "$router" --region="$rg" >/dev/null; fi
  if [[ "$started" == yes ]]; then
    if ssh_lab 'v=$(sudo /usr/bin/docker ps -q) && test -z "$v"' >/dev/null 2>&1; then
      g instances stop "$n" --zone="$z" --async >/dev/null
    else
      echo 'shutdown-refused:container-state-not-proven-idle'
    fi
  fi
  if [[ "$own_iap" == yes ]]; then g firewall-rules delete "$iap" >/dev/null; fi
  for t in {1..45}; do
    st=$(g instances describe "$n" --zone="$z" --format='value(status)')
    [[ "$st" == STOPPING ]] || break
    sleep 3
  done
  final=$(g networks describe "$net" --format='value(networkFirewallPolicyEnforcementOrder)')
  nats=$(g routers list --format=json | python3 -c 'import sys,json; print(sum(1 for r in json.load(sys.stdin) if r.get("network","").endswith("/"+sys.argv[1])))' "$net")
  nr=$(g firewall-rules list --filter="network~$net" --format='value(name)' | wc -l | tr -d ' ')
  if [[ "$st" == TERMINATED && "$nats" == 0 && "$nr" == 2 && "$final" == "$order" ]] &&
     ! g network-firewall-policies describe "$policy" --global >/dev/null 2>&1; then
     mark "cleanup verified: isolated; shut down"
     echo "removed=true vm=$st fallback-rules=$nr translation-routers=$nats"
  else
     mark "cleanup not verified"
     echo "removed=unconfirmed vm=$st fallback-rules=$nr translation-routers=$nats"
     rc=1
  fi
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
g instances describe "$n" --zone="$z" --format=json | python3 -c 'import json,sys; d=json.load(sys.stdin); a=d["networkInterfaces"]; assert d["status"]=="TERMINATED" and len(a)==1 and not a[0].get("accessConfigs") and not a[0].get("ipv6AccessConfigs") and a[0]["network"].endswith("/"+sys.argv[1]) and a[0]["subnetwork"].endswith("/"+sys.argv[2]); assert not d.get("serviceAccounts")' "$net" "$subnet"
g instances list --format=json | python3 -c 'import sys,json; xs=[d["name"] for d in json.load(sys.stdin) if any(i.get("network","").endswith("/"+sys.argv[1]) for i in d.get("networkInterfaces",[]))];assert xs==[sys.argv[2]]' "$net" "$n"
g firewall-rules list --filter="network~$net" --format=json | python3 -c 'import json,sys; x=json.load(sys.stdin); assert len(x)==2 and {r["direction"] for r in x}=={"INGRESS","EGRESS"} and all(r["denied"]==[{"IPProtocol":"all"}] and not r.get("disabled",False) for r in x)'
test "$(g networks describe "$net" --format='value(networkFirewallPolicyEnforcementOrder)')" = "$order"
g routers list --format=json | python3 -c 'import sys,json; assert not any(x.get("network","").endswith("/"+sys.argv[1]) for x in json.load(sys.stdin))' "$net"
g network-firewall-policies list --global --format=json | python3 -c 'import json,sys; assert not any(r["name"]==sys.argv[1] or any(a.get("attachmentTarget","").endswith("/"+sys.argv[2]) for a in r.get("associations",[])) for r in json.load(sys.stdin))' "$policy" "$net"
mark "before creating: association, network enforcement order, named NAT router, IAP, VM base state registered for cleanup"
phase=fqdn-firewall
own_policy=yes
g network-firewall-policies create "$policy" --global --description="Disposable isolated WhatsApp Web TLS admission" >/dev/null
g network-firewall-policies rules create 900 --firewall-policy="$policy" --global-firewall-policy --action=allow --direction=EGRESS --layer4-configs=tcp:443 --dest-fqdns=web.whatsapp.com,static.whatsapp.net --enable-logging >/dev/null
own_assoc=yes
g network-firewall-policies associations create --firewall-policy="$policy" --network="$net" --name="$association" --global-firewall-policy >/dev/null
own_order=yes
g networks update "$net" --network-firewall-policy-enforcement-order=BEFORE_CLASSIC_FIREWALL >/dev/null
phase=nat
own_router=yes
g routers create "$router" --region="$rg" --network="$net" >/dev/null
own_nat=yes
g routers nats create "$nat" --router="$router" --region="$rg" --nat-custom-subnet-ip-ranges="$subnet" --auto-allocate-nat-external-ips --endpoint-types=ENDPOINT_TYPE_VM >/dev/null
phase=lab-start
own_iap=yes
g firewall-rules create "$iap" --network="$net" --direction=INGRESS --action=ALLOW --rules=tcp:22 --source-ranges=35.235.240.0/20 --target-tags="$n" --priority=950 >/dev/null
started=yes
g instances start "$n" --zone="$z" >/dev/null
okay=no
for j in {1..12}; do if ssh_lab 'v=$(sudo /usr/bin/docker ps -q) && test -z "$v"' >/dev/null 2>&1; then okay=yes;break;fi; sleep 3; done
test "$okay" = yes
phase=measured-egress
ssh_lab 'set -eu
for host in web.whatsapp.com static.whatsapp.net; do
 code=$(/usr/bin/curl -4 --noproxy "*" --proto "=https" --connect-timeout 7 --max-time 14 -sS -o /dev/null -w "%{http_code}" "https://$host/")
 case "$code" in [234][0-9][0-9]) printf "tls-certificate-verified %s HTTP %s\n" "$host" "$code";; *) exit 19;; esac
done
set +e
check=$(/usr/bin/curl -4 --noproxy "*" --proto "=https" --connect-timeout 4 --max-time 6 -s -o /dev/null -w "%{http_code}" https://example.com/)
rc=$?
set -e
test "$rc" -eq 28 -a "$check" = 000
printf "external non-allowlisted TLS rejected (timeout, HTTP 000)\n"
printf "resolver="; /usr/bin/awk "/^nameserver /{print \$2}" /etc/resolv.conf
'
mark "live allowed certificate-verified TLS and outside-policy negative control"
phase=measured
