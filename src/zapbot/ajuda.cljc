(ns zapbot.ajuda
  "Apresentação do menu geral, sem interferir no roteamento ou nas permissões."
  (:require [clojure.string :as str]))

(defn- cmd [prefix exemplo]
  (str "`" prefix exemplo "`"))

(defn- linha [prefix exemplo descricao]
  (str "• " (cmd prefix exemplo) " · " descricao))

(defn texto [bot prefix]
  (let [c (partial cmd prefix)
        item (partial linha prefix)]
    (str/join
     "\n"
     [(str "🤖 *" bot " | Menu de comandos*")
      "Encontre o comando por categoria."
      ""
      "👥 *Grupo*"
      (item "retrospectiva [ano]" "Veja o ano do grupo e a sua participação.")
      (item "enquete <pergunta> | <opção 1> | <opção 2>" "Crie uma votação.")
      (str "  Vote com " (c "votar <número>") " ou encerre com " (c "enquete fechar") ".")
      (item "lembrete <tempo> <texto>" (str "Crie um lembrete. Veja os seus com " (c "lembretes") "."))
      (item "sorteio" "Sorteie uma pessoa do grupo.")
      (item "resuma [30m|8h|hoje|ontem]" "Resume as mensagens do período (sem período, resume todo o histórico disponível).")
      ""
      "🧰 *Utilidades*"
      (item "previsao [cidade]" "Previsão do tempo.")
      (item "noticias" "Últimas notícias.")
      (item "cotacao [PAR ...]" "Cotação de moedas.")
      (item "defina <palavra>" "Significado de uma palavra.")
      (item "traduza <frase>" "Tradução para português.")
      (item "pergunta <texto>" "Faça uma pergunta ao Odisseu.")
      (item "filme [nome]" (str "Sinopse e nota. Veja opções com " (c "filmes <nome>") ", " (c "genero listar") " ou " (c "oscar [ano]") "."))
      (item "musica [nome]" "Busque música pelo nome; sem nome, receba uma sugestão aleatória.")
      (item "musica <nome> | <artista opcional>" "Filtre as faixas pelo artista.")
      (item "musica genero <genero>" "Receba uma recomendação por gênero; use musica generos para listar.")
      (item "horoscopo [signo]" "Horóscopo do dia.")
      (item "apuracao [UF]" "Consulte a apuração de 2026.")
      (str "• " (c "piada [assunto]") " ou " (c "curiosidade [assunto]") ".")
      ""
      "🎮 *Jogos*"
      (item "pk" "Entre no Pokémon Odisseu.")
      (item "pk ajuda" "Veja os comandos e guias do jogo.")
      (item "pk novidades" "Confira o que mudou na última versão.")
      (str "• Mais jogos: " (str/join ", " (map c ["quiz" "velha" "naval" "adedonha" "bola8"])) ".")
      (item "rank" "Veja a pontuação do grupo.")
      ""
      "🛡️ *Administração*"
      (item "bloquear listar" "Admins: vejam o que está bloqueado no grupo.")
      (str "• " (c "bloquear <comando|jogos|tudo>") " e " (c "desbloquear <comando|jogos|tudo>") " · Só para admins.")
      (str "• " (c "bloquear anúncio") " ou " (c "desbloquear anúncio") " · Escolha se o grupo recebe avisos do Odisseu.")
      (item "ban" "Admins: responda à mensagem da pessoa ou marque quem quer remover.")
      (str "• " (c "status") " mostra a versão e o estado do bot; " (c "meuid") " mostra seu ID do WhatsApp.")
      ""
      "💡 <campo> é obrigatório; [campo] é opcional. Troque o campo pelo valor ao enviar."])))
