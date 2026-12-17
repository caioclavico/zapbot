"""Prepare a separate pairing+scope fixture from the reviewed native Node source.

Exact source anchors must match. This module never runs Node, opens egress,
copies a browser profile, or allows the derived bundle to start in production.
"""
import sys
from pathlib import Path


def once(src, old, new):
    if src.count(old)!=1:
        raise ValueError("test-native-source-anchor-divergent")
    return src.replace(old,new)


def derive(src):
    guard='''(defn- require-isolated-native-lab! []
  (let [e (.-env js/process)]
    (when-not (and (= "1" (aget e "ODISSEU_SCOPE_READ_ONLY_LAB"))
                   (= "staging" (aget e "APP_ENV"))
                   (= "1" (aget e "STAGING_BOOTSTRAP_GROUP"))
                   (= "1" (aget e "STAGING_ALLOW_QR"))
                   (= "false" (aget e "RELEASE_ANNOUNCER_ENABLED"))
                   (= "false" (aget e "RELEASE_ANNOUNCEMENT_GROUP_BATCH"))
                   (= "false" (aget e "ALLOW_ALL_GROUPS"))
                   (= "a6-independent-lab" (aget e "WWEBJS_CLIENT_ID"))
                   (= "/app/.wwebjs_auth_staging" (aget e "WWEBJS_DATA_PATH")))
      (throw (js/Error. "isolated-native-whatsapp-config-refused")))))

(defn main [& _args]
  (require-isolated-native-lab!)'''
    src=once(src,"(defn main [& _args]",guard)
    old='''(when (and (not config/staging-bootstrap-group?)
                       (not config/staging-allow-qr?)
                       (platform/enabled?))
              (.startFromEnv release-scope-reader'''
    new='''(when config/staging-bootstrap-group?
              (.startFromEnv release-scope-reader'''
    src=once(src,old,new)
    src=once(src,'''(.eligibleGroups release-scope-reader
                                    #js {:activeGroups active-groups
                                         :authorized release-group-authorized?
                                         :permits release-group-permits?})''',
             '''(-> (active-groups)
                                      (p/then (fn [groups]
                                                (when-not (and (js/Array.isArray groups)
                                                               (<= 1 (.-length groups) 300)
                                                               (.every groups (fn [id]
                                                                 (and (string? id)
                                                                   (some? (re-matches #"[0-9]{5,24}(?:-[0-9]{5,24})?@g\\.us" id))))))
                                                  (throw (js/Error. "test-live-scope-unavailable")))
                                                (->> (array-seq groups) distinct sort clj->js))))''')
    src=once(src,'''(agendar-descoberta-http!)))))]''','''(do nil)))))]''')
    src=once(src,'''(configurar-envio-seguro! client)''',
             '''(set! (.-sendMessage client) (fn [& _] (throw (js/Error. "test-send-blocked"))))''')
    src=once(src,'''(.on client "ready" (fn [] (when (.acceptingReady recovery) (on-ready client release-coordinator))))''',
             '''(.on client "ready" (fn [] (when (.acceptingReady recovery) (js/console.log "[lab-scope] WhatsApp READY"))))''')
    return src


if __name__=="__main__":
    orig,dest=map(Path,sys.argv[1:])
    with dest.open("x") as f:
        f.write(derive(orig.read_text()))
