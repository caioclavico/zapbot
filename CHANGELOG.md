# Versões do Odisseu

## 0.22.0 — candidata, ainda não publicada

- `!pk info`: mostra a versão, o que dá para jogar e os comandos mais úteis.

## Referência anterior: 0.21.0

O pacote da revisão de produção `fda51b61782a` declara `0.21.0`. Outros
deploys antigos também podem declarar essa versão; não reetiquete esses commits.

## Como publicar uma versão

- Use o SemVer já adotado pelo projeto. Use patch para correções e minor para
  novos recursos compatíveis. Revise mudanças incompatíveis separadamente.
- Atualize `package.json` e os campos de versão raiz do `package-lock.json`
  juntos e descreva as mudanças aqui. O jogo lê a versão do mesmo pacote
  presente na imagem em execução, não do último tag do Git.
- Depois da janela oficial e da validação em produção, crie uma tag anotada
  `vX.Y.Z` no SHA exato validado. Publique explicitamente a tag, nunca mova
  uma tag já publicada e não use a tag para autorizar um deploy.
- Confira que `!pk info` mostra a versão que acabou de ser etiquetada.
