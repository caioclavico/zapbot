(ns zapbot.moderacao-test
  (:require [cljs.test :refer-macros [async deftest is]]
            [promesa.core :as p]
            [zapbot.moderacao :as mod]))

(deftest ban-verifica-admin-bot-e-alvo-no-chat
  (async done
    (let [gid "12345@g.us"
          admin "51001@c.us"
          self "51002@c.us"
          self-lid "72002@lid"
          target "51003@c.us"
          lid "72003@lid"
          calls (atom [])
          member (fn [id role] #js {:id #js {:_serialized id} :isAdmin role :isSuperAdmin false})
          participants (atom #js [(member admin true)])
          refreshed (atom #js [(member admin true) (member self-lid true) (member lid false)])
          mentions (atom #js [#js {:id #js {:_serialized target}}])
          quote (atom nil)
          status (atom 200)
          remove-confirmed? (atom true)
          chat #js {:id #js {:_serialized gid}
                    :removeParticipants (fn [ids]
                                          (swap! calls conj (vec ids))
                                          (when (and (= @status 200) @remove-confirmed?)
                                            (reset! refreshed #js [(member admin true) (member self true)]))
                                          (p/resolved #js {:status @status}))}
          message #js {:from gid :author admin
                       :client #js {:info #js {:wid #js {:_serialized self}}
                                    :getContactLidAndPhone (fn [ids]
                                                            (p/resolved (if (= target (aget ids 0))
                                                                          #js [#js {:pn target :lid lid}]
                                                                          #js [])))
                                    :pupPage #js {:evaluate (fn [_ group]
                                                              (p/resolved (if group
                                                                            #js {:id group :participants @refreshed}
                                                                            #js {:pn self :lid self-lid})))}}
                       :getChat (fn [] (set! (.-participants chat) @participants) (p/resolved chat))
                       :getMentions (fn [] (p/resolved @mentions))
                       :getQuotedMessage (fn [] (p/resolved @quote))}]
      (-> (p/let [r (mod/banir message)
                  _ (is (re-find #"FIM DA JORNADA" r))
                  _ (is (not (re-find #"51003|72003" r)))
                  _ (is (= [[lid]] @calls))
                  _ (reset! participants #js [(member admin false) (member self true) (member lid false)])
                  r (mod/banir message)
                  _ (is (re-find #"administrador do grupo" r))
                  _ (reset! participants #js [(member admin true) (member self false) (member lid false)])
                  r (mod/banir message)
                  _ (is (re-find #"Preciso" r))
                  _ (reset! participants #js [(member admin true) (member self true) (member self-lid false) (member lid false)])
                  r (mod/banir message)
                  _ (is (re-find #"Não consegui confirmar se sou admin" r))
                  _ (is (= [[lid]] @calls))
                  _ (reset! participants #js [(member admin true) (member self true) (member lid false)])
                  _ (reset! mentions #js [#js {:id target} #js {:id lid}])
                  r (mod/banir message)
                  _ (is (re-find #"apenas uma" r))
                  _ (reset! mentions #js [#js {:id "9999@c.us"}])
                  r (mod/banir message)
                  _ (is (re-find #"confirmar o participante" r))
                  _ (reset! mentions #js [])
                  _ (set! (.-hasQuotedMsg message) true)
                  _ (reset! quote #js {:from "99999@g.us" :author target})
                  r (mod/banir message)
                  _ (is (re-find #"Marque" r))
                  _ (is (= [[lid]] @calls))
                  _ (reset! quote #js {:from gid :author target})
                  _ (reset! status 403)
                  r (mod/banir message)]
            (is (re-find #"não confirmou" r))
            (is (= [[lid] [lid]] @calls))
            (p/let [_ (reset! status 200)
                    _ (reset! refreshed #js [(member admin true) (member self true) (member lid false)])
                    _ (reset! remove-confirmed? false)
                    r (mod/banir message)]
              (is (re-find #"não consegui confirmar" r))
              (is (not (re-find #"FIM DA JORNADA" r)))
              (is (= [[lid] [lid] [lid]] @calls))))
          (p/catch (fn [e] (is false (str e))))
          (p/finally done)))))
