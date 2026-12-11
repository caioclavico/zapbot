(ns zapbot.moderacao
  "Comando !ban - remove um participante do grupo (requer que o bot e quem
  chamou o comando sejam administradores, ou que o número esteja em ADMIN_NUMBERS)."
  (:require [promesa.core :as p]
            [zapbot.config :as config]))

(def ^:private grupo-admin (js/require "../scripts/lib/odisseu-group-admin.cjs"))

(defn- alvo-mencionado [message]
  (p/let [mencionados (.getMentions message)]
    (when (seq mencionados) (.. (first mencionados) -id -_serialized))))

(defn- alvo-citado [message]
  (if (.-hasQuotedMsg message)
    (p/let [quoted (.getQuotedMessage message)]
      (or (.-author quoted) (.-from quoted)))
    (p/resolved nil)))

(defn- resolver-alvo [message]
  (p/let [alvo (alvo-mencionado message)]
    (if alvo alvo (alvo-citado message))))

(defn banir [message]
  (if-not (.groupId grupo-admin (if (.-fromMe message) (.-to message) (.-from message)))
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
              (if-not alvo
                "❓ Marque a pessoa (@numero) ou responda a mensagem dela junto com !ban."
                (p/let [_ (.removeParticipants (.-chat verificacao) #js [alvo])]
                  "✅ Pessoa removida do grupo.")))))
        (p/catch (fn [err]
                   (js/console.error "Erro ao banir:" err)
                   "❌ Não consegui remover a pessoa. Verifique se sou administrador do grupo.")))))
