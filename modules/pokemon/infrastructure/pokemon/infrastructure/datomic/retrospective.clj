(ns pokemon.infrastructure.datomic.retrospective
  "Resumo anual privado da trajetória registrada em eventos canônicos do jogo."
  (:require [clojure.edn :as edn]
            [datomic.client.api :as d]
            [pokemon.domain.errors :as err]
            [pokemon.domain.identities :as identities])
  (:import [java.time Instant LocalDate ZoneId]))

(def ^:private labels
  {:wild-captured :wild-captures
   :evolved :evolutions
   :gym-won :gym-wins
   :pvp-won :pvp-wins
   :raid-joined :raids-joined})

(def ^:private max-rows 20000)

(defn- retained-event [chat player start end raw]
  (let [event (try (edn/read-string raw) (catch Exception _ nil))]
    (when (and (map? event) (= chat (:chat-id event)) (= player (:player-id event))
               (contains? labels (:type event)))
      (when-let [instant (try (Instant/parse (:instant event)) (catch Exception _ nil))]
        (when (and (not (.isBefore instant start)) (.isBefore instant end))
          {:metric (labels (:type event)) :instant instant})))))

(defn summarize
  "One immutable Datomic view, scoped by chat/player and their save entities.
  Events are counted once by entity (unique canonical source); imported saves
  and current collection are deliberately not treated as historical events."
  ([db chat player year]
   (summarize db chat player year (Instant/now)
              (or (not-empty (System/getenv "RETROSPECTIVA_TIMEZONE")) "America/Campo_Grande")))
  ([db chat player year now timezone]
   (let [zone (ZoneId/of timezone)
         current (.getYear (.atZone now zone))
         year (cond
                (nil? year) current
                (and (string? year) (re-matches #"20[0-9]{2}" year)) (Integer/parseInt year)
                :else (throw (err/error :invalid_query {:field "year"})))
         _ (when (> year current) (throw (err/error :invalid_query {:field "year"})))
         pk (identities/player-key chat player)
         player-row (d/pull db '[:db/id] [:player/key pk])
         _ (when-not (:db/id player-row) (throw (err/error :player_not_found {})))
         start (.toInstant (.atStartOfDay (LocalDate/of year 1 1) zone))
         end (.toInstant (.atStartOfDay (LocalDate/of (inc year) 1 1) zone))
         ;; Keep query bounded and do not return any event payload to the caller.
         ;; Historical events are dated at the writer, not at the time of export.
         rows (d/q {:query '[:find ?event ?data
                             :in $ ?player
                             :where [?save :save/player ?player]
                                    [?event :mission-event/save ?save]
                                    [?event :mission-event/data-edn ?data]]
                    :args [db (:db/id player-row)] :limit (inc max-rows)})
         _ (when (> (count rows) max-rows)
             (throw (ex-info "pokemon_retrospective_limit" {})))
         events (keep #(retained-event chat player start end (second %)) rows)
         days (set (map #(str (.toLocalDate (.atZone ^Instant (:instant %) zone))) events))]
     {:year year
      :event-count (count events)
      :active-days (count days)
      :first-recorded-day (first (sort days))
      :last-recorded-day (last (sort days))
      :stats (frequencies (map :metric events))})))
