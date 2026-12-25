(ns zapbot.moderacao
  "Comando !ban - remove um participante do grupo (requer que o bot e quem
  chamou o comando sejam administradores, ou que o número esteja em ADMIN_NUMBERS)."
  (:require [promesa.core :as p]
            [zapbot.config :as config]))

(def ^:private grupo-admin (js/require "../src/js/adapters/whatsapp/odisseu-group-admin.cjs"))

(defn- alvo-mencionado [message]
  (p/let [mencionados (.getMentions message)]
    (cond
      (> (count mencionados) 1) :ambiguous
      (= (count mencionados) 1) (or (.serial grupo-admin (.-id (first mencionados))) :ambiguous)
      :else nil)))

(defn- alvo-citado [message]
  (if (.-hasQuotedMsg message)
    (p/let [quoted (.getQuotedMessage message)]
      (let [gid (.serial grupo-admin (if (.-fromMe message) (.-to message) (.-from message)))
            quoted-gid (.serial grupo-admin (if (.-fromMe quoted) (.-to quoted) (.-from quoted)))]
        (when (= gid quoted-gid)
          (.serial grupo-admin (or (.-author quoted) (.-from quoted))))))
    (p/resolved nil)))

(defn- resolver-alvo [message]
  (p/let [alvo (alvo-mencionado message)]
    (if alvo alvo (alvo-citado message))))

(defn banir [message]
  (if-not (.groupId grupo-admin (.serial grupo-admin (if (.-fromMe message) (.-to message) (.-from message))))
    (p/resolved "⚠️ Esse comando só funciona em grupos.")
    (-> (p/let [verificacao (.inspectGroupAdmin grupo-admin message
                               #js {:configured (into-array config/admin-numbers)
                                    :requireGroup true :checkBot true})
                autor (.-actor verificacao)
                bot (.-bot verificacao)]
          (cond
            (= "unavailable" autor)
            "⚠️ Não consegui confirmar se você é admin neste grupo. Ninguém foi removido. Tente de novo em instantes."

            (not= "admin" autor)
            "🚫 Você precisa ser administrador do grupo para usar esse comando."

            (= "unavailable" bot)
            "⚠️ Não consegui confirmar se sou admin neste grupo. Ninguém foi removido."

            (not= "admin" bot)
            "🚫 Preciso ser administrador do grupo para poder remover alguém."

            :else
            (p/let [alvo (resolver-alvo message)]
              (cond
                (= :ambiguous alvo)
                "❓ Marque apenas uma pessoa. Ninguém foi removido."

                (nil? alvo)
                "❓ Marque a pessoa (@numero) ou responda a mensagem dela junto com !ban."

                :else
                (p/let [membro (.resolveGroupMember grupo-admin message verificacao alvo)]
                  (if-not membro
                    "⚠️ Não consegui confirmar o participante neste grupo. Ninguém foi removido."
                    (p/let [resultado (.removeParticipants (.-chat verificacao) #js [membro])]
                      (if (= 200 (.-status resultado))
                        (p/let [confirmado (.confirmGroupRemoval grupo-admin message verificacao alvo membro)]
                          (if confirmado
                            "⚓ *FIM DA JORNADA*\n\nO integrante foi removido do grupo por decisão da administração.\n\nOdisseu segue viagem. As regras valem para todos. 🌊"
                            "⚠️ Solicitação aceita pelo WhatsApp, mas não consegui confirmar a remoção. Confira os participantes antes de repetir."))
                        "❌ O WhatsApp não confirmou a remoção."))))))))
        (p/catch (fn [err]
                   (js/console.error "Erro ao banir:" err)
                   "❌ Não consegui remover a pessoa. Verifique se sou administrador do grupo.")))))
