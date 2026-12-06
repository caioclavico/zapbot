"""Gera apenas agregados de uma exportação de grupo autorizada, sem mídia."""
import argparse
import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import io
import json
import os
from pathlib import Path
import re
import tempfile
import zipfile
import unicodedata

MARCADORES = (
    re.compile(r"^[\u200e\u200f]?\[(\d{1,2}/\d{1,2}/\d{2,4}), (\d{1,2}:\d{2}(?::\d{2})?)\] (.*)$"),
    re.compile(r"^[\u200e\u200f]?(\d{1,2}/\d{1,2}/\d{2,4}),? (\d{1,2}:\d{2}(?::\d{2})?) - (.*)$"),
)
AVISO = re.compile(r"entrou usando|saiu do grupo|adicionou|removeu|mudou|alterou|foi adicionado|"
                   r"agora é admin|foi removid|solicitou|código de segurança|criou o grupo|"
                   r"grupo a partir da comunidade", re.IGNORECASE)
ID_GRUPO = re.compile(r"[0-9]+(?:-[0-9]+)?@g\.us")
ID_PESSOA = re.compile(r"[0-9]+@(?:c\.us|lid)")
MAX_EXPORTACAO = 64 * 1024 * 1024
MAX_VINCULOS = 512 * 1024


def ler_exportacao(arquivo):
    if arquivo.suffix.lower() != ".zip":
        with arquivo.open("rb") as f:
            dados = f.read(MAX_EXPORTACAO + 1)
    else:
        with zipfile.ZipFile(arquivo) as z:
            membros = [i for i in z.infolist() if not i.is_dir() and i.filename.lower().endswith(".txt")]
            if len(membros) != 1 or membros[0].file_size > MAX_EXPORTACAO:
                raise ValueError("Exporte sem mídia, com um único TXT de até 64 MiB.")
            with z.open(membros[0]) as f:
                dados = f.read(MAX_EXPORTACAO + 1)
    if len(dados) > MAX_EXPORTACAO:
        raise ValueError("A exportação excede 64 MiB.")
    return dados.decode("utf-8-sig")


@dataclass
class Atividade:
    mensagens: int = 0
    comandos: int = 0
    dias: Counter = field(default_factory=Counter)

    def registrar(self, dia, comando):
        self.mensagens += 1
        self.comandos += bool(comando)
        self.dias[dia] += 1


def validar_vinculos(vinculos):
    if not isinstance(vinculos, dict):
        raise ValueError("Os vínculos precisam ser um objeto JSON.")
    autoria, pessoas = {}, {}
    for uid, vinculo in vinculos.items():
        if not isinstance(uid, str) or not ID_PESSOA.fullmatch(uid) or not isinstance(vinculo, dict):
            raise ValueError("Informe apenas vínculos verificados por ID do WhatsApp.")
        autores = vinculo.get("autores")
        if not isinstance(autores, list) or not autores or not all(isinstance(n, str) and n.strip() for n in autores):
            raise ValueError("Cada vínculo precisa listar nomes de autor verificados.")
        entrada = vinculo.get("entrada")
        if entrada is not None and (not isinstance(entrada, str) or date.fromisoformat(entrada).isoformat() != entrada):
            raise ValueError("Use AAAA-MM-DD para a data de entrada confirmada.")
        for autor in autores:
            autor = autor.strip("\u200e\u200f ")
            if autor in autoria or not autor:
                raise ValueError("O mesmo nome exportado não pode aparecer em dois vínculos ou ser repetido.")
            autoria[autor] = uid
        pessoas[uid] = (entrada, Atividade())
    return autoria, pessoas


def gerar_cartao(texto, ano, vinculos, prefixo="!", bot_autores=(), timezone="America/Campo_Grande", antes_epoch_ms=None, depois_epoch_ms=None):
    if antes_epoch_ms is not None and (type(antes_epoch_ms) is not int or not 1_000_000_000_000 <= antes_epoch_ms <= 4_102_444_800_000):
        raise ValueError("Corte de ativação inválido.")
    tz = ZoneInfo(timezone)
    autoria, pessoas = validar_vinculos(vinculos)
    if not prefixo or len(prefixo) > 8 or any(c.isspace() for c in prefixo):
        raise ValueError("Prefixo de comando inválido.")
    comandos = re.compile(r"^\s*" + re.escape(prefixo) + r"[^\W\d_]", re.UNICODE)
    bots = {a.strip("\u200e\u200f ") for a in bot_autores}
    if bots & autoria.keys():
        raise ValueError("O autor do bot não pode ser vinculado a um participante.")
    grupo = Atividade()
    respostas_bot = 0
    cobertura_ano, inicio_exportacao, fim_exportacao = set(), None, None
    maior_evento_ms = 0
    for linha in io.StringIO(texto):
        m = MARCADORES[0].match(linha) or MARCADORES[1].match(linha)
        if not m:
            continue
        data, hora, conteudo = m.groups()
        try:
            formato = "%d/%m/%Y" if len(data.rsplit("/", 1)[-1]) == 4 else "%d/%m/%y"
            segundos = hora.count(":") == 2
            instante = datetime.strptime(data + " " + hora, formato + (" %H:%M:%S" if segundos else " %H:%M"))
            dia = instante.date().isoformat()
            # Se o TXT não traz segundos, não presumimos início do minuto.
            limite = instante if segundos else instante + timedelta(seconds=59)
            # Durante transições de fuso, use a interpretação mais tardia.
            ate_ms = max(int(limite.replace(tzinfo=tz, fold=f).timestamp() * 1000)
                         for f in (0, 1))
        except ValueError:
            continue
        # Quando existe uma exportação nova, retire a parte já coberta pelo
        # contador. O minuto impreciso que encosta no corte não é importado.
        if antes_epoch_ms is not None and ate_ms >= antes_epoch_ms:
            continue
        if depois_epoch_ms is not None and min(int(instante.replace(tzinfo=tz, fold=f).timestamp() * 1000)
                                              for f in (0, 1)) <= depois_epoch_ms:
            continue
        # A retrospectiva de um ano passado não incorpora atividade de anos seguintes.
        if int(dia[:4]) > ano:
            continue
        inicio_exportacao = min(inicio_exportacao or dia, dia)
        fim_exportacao = max(fim_exportacao or dia, dia)
        no_ano = dia[:4] == str(ano)
        if no_ano:
            cobertura_ano.add(dia)
            maior_evento_ms = max(maior_evento_ms, ate_ms)
        autor, sep, corpo = conteudo.partition(": ")
        if not sep or (corpo.startswith("\u200e") and AVISO.search(corpo)):
            continue
        autor = autor.strip("\u200e\u200f ")
        if not autor:
            continue
        if autor in bots:
            if no_ano:
                respostas_bot += 1
            continue
        comando = comandos.match(corpo.lstrip("\u200e\u200f")) is not None
        if no_ano:
            grupo.registrar(dia, comando)
        if autor in autoria:
            entrada, pessoal = pessoas[autoria[autor]]
            if entrada is None or dia >= entrada:
                pessoal.registrar(dia, comando)
    if not grupo.mensagens:
        raise ValueError("Não há mensagens de participantes no ano escolhido.")
    pico = min(grupo.dias, key=lambda d: (-grupo.dias[d], d))
    cartoes = {}
    for uid, (entrada, a) in pessoas.items():
        if a.mensagens:
            cartoes[uid] = {"entrada": entrada, "primeiroRegistro": min(a.dias),
                            "mensagens": a.mensagens, "dias": len(a.dias),
                            "diasRegistrados": sorted(a.dias),
                            "comandos": a.comandos, "mensagensDiaPicoGrupo": a.dias[pico]}
    agregado = {"mensagens": grupo.mensagens, "diaPico": pico,
                "mensagensPico": grupo.dias[pico], "comandos": grupo.comandos,
                "mensagensPorDia": dict(sorted(grupo.dias.items()))}
    if bots:
        agregado["mensagensBot"] = respostas_bot
    return {"schema": 2, "ano": ano,
            "coberturaGrupo": {"inicio": min(cobertura_ano), "fim": max(cobertura_ano), "fimEventoEpochMs": maior_evento_ms,
                               "timezone": timezone},
            "coberturaExportacao": {"inicio": inicio_exportacao, "fim": fim_exportacao},
            "grupo": agregado, "pessoas": cartoes}


# Use the export's type tag as well as its extension. A document with a
# .jpg suffix and an unreferenced ZIP member are not photo messages.
MIDIAS_EXPORTADAS = {
    "photo": ("fotos", {"jpg", "jpeg", "png", "heic"}),
    "image": ("fotos", {"jpg", "jpeg", "png", "heic"}),
    "video": ("videos", {"mp4", "mov", "3gp"}),
    "sticker": ("figurinhas", {"webp"}),
    "audio": ("audios", {"opus", "ogg", "m4a", "mp3", "aac"}),
    "ptt": ("audios", {"opus", "ogg", "m4a", "mp3", "aac"}),
}
ARQ_MIDIA = re.compile(r"(?<![\w-])(\d+-(photo|image|video|sticker|audio|ptt)-[\w.-]+\.([a-z0-9]+))\b")


def midias_referenciadas(zip_path, texto, ano, timezone, corte):
    tz = ZoneInfo(timezone)
    with zipfile.ZipFile(zip_path) as z:
        nomes = Counter(Path(i.filename).name.casefold() for i in z.infolist() if not i.is_dir())
    achados = defaultdict(set)
    categorias = {}
    # First line and continuation lines can carry the generated filename.
    # Never read the bytes of the files to classify them.
    atual = None
    for linha in texto.splitlines():
        m = MARCADORES[0].match(linha) or MARCADORES[1].match(linha)
        if m:
            data, hora, conteudo = m.groups()
            atual = None
            autor, sep, corpo = conteudo.partition(": ")
            if not sep or not autor.strip("\u200e\u200f ") or (corpo.startswith("\u200e") and AVISO.search(corpo)):
                continue
            try:
                formato = "%d/%m/%Y" if len(data.rsplit("/", 1)[-1]) == 4 else "%d/%m/%y"
                segundos = hora.count(":") == 2
                instante = datetime.strptime(data + " " + hora, formato + (" %H:%M:%S" if segundos else " %H:%M"))
                ate = instante if segundos else instante + timedelta(seconds=59, milliseconds=999)
                ms = max(int(ate.replace(tzinfo=tz, fold=f).timestamp() * 1000) for f in (0, 1))
                atual = (instante.year, ms)
            except ValueError:
                continue
            linha = corpo
        if atual is None:
            continue
        linha = "".join(c for c in unicodedata.normalize("NFC", linha.casefold())
                        if unicodedata.category(c) != "Cf")
        for nome, rotulo, ext in ARQ_MIDIA.findall(linha):
            campo, permitidos = MIDIAS_EXPORTADAS[rotulo]
            if ext in permitidos and nomes[nome] == 1:
                achados[nome].add(atual)
                categorias[nome] = campo
    return dict(Counter(categorias[n] for n, datas in achados.items()
                        if len(datas) == 1 and any(y == ano and ms < corte for y, ms in datas)))


def completar_cartao(cartao, zip_path, ano, timezone, corte, prefixo="!"):
    if cartao.get("schema") != 2 or cartao.get("ano") != ano:
        raise ValueError("Cartão-base de outro ano ou formato.")
    if "coberturaMidias" in cartao:
        raise ValueError("Use o cartão-base anterior à complementação.")
    cobertura = cartao["coberturaGrupo"]
    ultimo = cobertura["fimEventoEpochMs"]
    if cobertura["timezone"] != timezone or not isinstance(ultimo, int) or ultimo >= corte:
        raise ValueError("Cartão-base sem limite seguro para completar.")
    texto = ler_exportacao(zip_path)
    grupo = cartao["grupo"]
    # Keep existing history. The new archive may omit older rows due to export limits.
    try:
        extra = gerar_cartao(texto, ano, {}, prefixo, timezone=timezone,
                             antes_epoch_ms=corte, depois_epoch_ms=ultimo)
    except ValueError as exc:
        if str(exc) != "Não há mensagens de participantes no ano escolhido.":
            raise
        extra = None
    if extra:
        dias = Counter(grupo["mensagensPorDia"]) + Counter(extra["grupo"]["mensagensPorDia"])
        pico = min(dias, key=lambda d: (-dias[d], d))
        grupo.update(mensagens=sum(dias.values()), comandos=grupo["comandos"] + extra["grupo"]["comandos"],
                     mensagensPorDia=dict(sorted(dias.items())), diaPico=pico, mensagensPico=dias[pico])
        for key in ("fim", "fimEventoEpochMs"):
            cobertura[key] = max(cobertura[key], extra["coberturaGrupo"][key])
        cartao["coberturaExportacao"]["fim"] = max(cartao["coberturaExportacao"]["fim"],
                                                  extra["coberturaExportacao"]["fim"])
        # The old personal peak is not evidence for the newly selected group peak.
        for pessoa in cartao["pessoas"].values():
            pessoa.pop("mensagensDiaPicoGrupo", None)
    grupo["midias"] = midias_referenciadas(zip_path, texto, ano, timezone, corte)
    cartao["coberturaMidias"] = {"timezone": timezone, "antesEventoEpochMs": corte}
    return cartao


def nome_comparavel(nome):
    nome = unicodedata.normalize("NFC", nome.lower()).replace("\uFE0E", "").replace("\uFE0F", "")
    return " ".join("".join(" " if unicodedata.category(c)[0] in ("P", "S", "Z")
                           else c for c in nome).split())


def montar_indice_vinculos(cartao_raw, grupo_id, primario, corte, timezone, prefixo="!",
                         extra=None, base_ate=None, reservas=None, bot_autores=()):
    """Agrega autoria sem persistir nomes, mensagens ou identificadores não verificados."""
    cartao = json.loads(cartao_raw)
    atual = cartao["coberturaGrupo"]
    if (not ID_GRUPO.fullmatch(grupo_id) or cartao["schema"] != 2 or cartao["ano"] != 2026
            or atual["timezone"] != timezone or atual["fimEventoEpochMs"] >= corte
            or bool(extra is not None) != bool(base_ate is not None)
            or (base_ate is not None and not 0 < base_ate < corte)):
        raise ValueError("Cartão ou cortes incompatíveis com o grupo.")
    fontes = [(primario, corte if base_ate is None else base_ate + 1, None)]
    if extra is not None:
        fontes.append((extra, corte, base_ate))
    # Exact author label, no fuzzy matching; NFC collisions stay ineligible.
    formas = defaultdict(set)
    for texto, _, _ in fontes:
        for linha in io.StringIO(texto):
            m = MARCADORES[0].match(linha) or MARCADORES[1].match(linha)
            if not m:
                continue
            autor, sep, _ = m[3].partition(": ")
            autor = autor.strip("\u200e\u200f ")
            nome = unicodedata.normalize("NFC", autor.strip())
            if sep and nome and len(nome.encode("utf-16-le")) <= 200 and not any(
                    unicodedata.category(c) in ("Cc", "Cf") for c in nome):
                formas[nome].add(autor)
    if len(formas) > 2000:
        raise ValueError("Muitos nomes para o piloto de confirmação.")
    bot_autores = {n.strip("\u200e\u200f ") for n in bot_autores}
    reservas = reservas or {}
    validar_vinculos(reservas)
    if set(reservas) != set(cartao["pessoas"]):
        raise ValueError("Cada vínculo já existente precisa de reserva explícita.")
    chave = lambda nome: hashlib.sha256("\0".join(("retro-claims-v1", grupo_id, nome)).encode()).hexdigest()
    reservados = {}
    for id_pessoa, vinculo in reservas.items():
        for a in vinculo["autores"]:
            k = chave(unicodedata.normalize("NFC", a.strip("\u200e\u200f ")))
            if k in reservados:
                raise ValueError("Reserva de nome ambígua.")
            reservados[k] = id_pessoa
    escolhidos = sorted((n, next(iter(f))) for n, f in formas.items() if len(f) == 1
                        and next(iter(f)) not in bot_autores and chave(n) not in reservados)
    sinteticos = {f"{i}@lid": {"autores": [autor], "entrada": "2026-01-01"}
                  for i, (_, autor) in enumerate(escolhidos, 1)}
    por_dia, comandos, pessoas = Counter(), 0, {}
    for texto, antes, depois in fontes:
        parte = gerar_cartao(texto, 2026, sinteticos, prefixo, bot_autores=bot_autores,
                             timezone=timezone, antes_epoch_ms=antes, depois_epoch_ms=depois)
        por_dia.update(parte["grupo"]["mensagensPorDia"])
        comandos += parte["grupo"]["comandos"]
        for i, item in parte["pessoas"].items():
            a = pessoas.setdefault(i, [0, 0, set()])
            a[0] += item["mensagens"]
            a[1] += item["comandos"]
            a[2].update(item["diasRegistrados"])
    if dict(por_dia) != cartao["grupo"]["mensagensPorDia"] or comandos != cartao["grupo"]["comandos"]:
        raise ValueError("As fontes não reproduzem o total diário do cartão instalado.")
    entries = {}
    for i, (nome, _) in enumerate(escolhidos, 1):
        registro = pessoas.get(f"{i}@lid")
        if registro:
            mensagens, comandos, dias = registro
            dias = sorted(dias)
            entries[chave(nome)] = {"entrada": None, "primeiroRegistro": dias[0],
                                    "mensagens": mensagens, "comandos": comandos, "dias": len(dias),
                                    "diasRegistrados": dias}
    variantes = defaultdict(set)
    # Include all observed spellings and reservations before deciding uniqueness.
    # Never make a reserved or otherwise ineligible alias selectable by fallback.
    nomes_reservados = {unicodedata.normalize("NFC", n.strip("\u200e\u200f "))
                        for registro in reservas.values() for n in registro["autores"]}
    for nome in set(formas) | nomes_reservados:
        comparavel = nome_comparavel(nome)
        if comparavel:
            variantes[comparavel].add(chave(nome))
    mapa_variantes = {}
    for nome, chaves in variantes.items():
        k = hashlib.sha256("\0".join(("retro-claims-variant-v1", grupo_id, nome)).encode()).hexdigest()
        candidato = next(iter(chaves)) if len(chaves) == 1 else None
        mapa_variantes[k] = candidato if candidato in entries else None
    return {"schema": 1, "group": grupo_id, "year": 2026, "cut": corte, "timezone": timezone,
            "cardSha": hashlib.sha256(cartao_raw).hexdigest(), "entries": entries, "reserved": reservados,
            "variants": mapa_variantes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exportacao", type=Path, help="TXT ou ZIP exportado sem mídia")
    parser.add_argument("--grupo", required=True, help="ID do grupo terminado em @g.us")
    parser.add_argument("--nome", help=argparse.SUPPRESS)  # Compatibilidade com o importador inicial.
    parser.add_argument("--ano", type=int, required=True)
    parser.add_argument("--vinculos", type=Path, help="JSON privado com vínculos verificados")
    parser.add_argument("--prefixo", default="!")
    parser.add_argument("--timezone", default="America/Campo_Grande", help="Fuso local dos horários no TXT")
    parser.add_argument("--antes-epoch-ms", type=int, help="Corte exclusivo, a partir da ativação verificada do contador")
    parser.add_argument("--completar-cartao", type=Path, help="Cartão agregado existente; complementa só fora da sobreposição")
    parser.add_argument("--autor-bot", action="append", default=[], help="Nome de autor exportado e confirmado como o bot")
    parser.add_argument("--diretorio", type=Path, default=Path("data/retrospectiva"))
    parser.add_argument("--indice-confirmacao", type=Path, help="Cartão de produção exato para preparar o índice de 2026")
    parser.add_argument("--historico-extra", type=Path, help="Segundo arquivo usado para completar o cartão")
    parser.add_argument("--base-ate", type=int, help="Último timestamp inclusivo da primeira fonte")
    args = parser.parse_args()
    if not ID_GRUPO.fullmatch(args.grupo) or not 2000 <= args.ano <= 9999:
        parser.error("Informe um ID de grupo válido e um ano a partir de 2000.")
    try:
        vinculos = {}
        if args.vinculos:
            with args.vinculos.open("rb") as f:
                raw = f.read(MAX_VINCULOS + 1)
            if len(raw) > MAX_VINCULOS:
                raise ValueError("Arquivo de vínculos excede 512 KiB.")
            vinculos = json.loads(raw)
        if args.indice_confirmacao:
            if args.ano != 2026 or args.completar_cartao or not args.antes_epoch_ms:
                raise ValueError("O índice requer ano 2026, cartão exato e corte de ativação.")
            raw_card = args.indice_confirmacao.read_bytes()
            if len(raw_card) > MAX_VINCULOS:
                raise ValueError("Cartão-base grande demais.")
            cartao = montar_indice_vinculos(raw_card, args.grupo, ler_exportacao(args.exportacao),
                       args.antes_epoch_ms, args.timezone, args.prefixo,
                       ler_exportacao(args.historico_extra) if args.historico_extra else None,
                       args.base_ate, vinculos, args.autor_bot)
        elif args.completar_cartao:
            if args.vinculos or args.autor_bot or args.exportacao.suffix.lower() != ".zip":
                raise ValueError("Complementação de grupo exige ZIP e não adiciona vínculos.")
            if type(args.antes_epoch_ms) is not int or not 1_000_000_000_000 <= args.antes_epoch_ms <= 4_102_444_800_000:
                raise ValueError("A complementação exige o corte de ativação.")
            with args.completar_cartao.open("rb") as f:
                raw = f.read(MAX_VINCULOS + 1)
            if len(raw) > MAX_VINCULOS:
                raise ValueError("Cartão-base grande demais.")
            cartao = completar_cartao(json.loads(raw), args.exportacao, args.ano, args.timezone, args.antes_epoch_ms, args.prefixo)
        else:
            cartao = gerar_cartao(ler_exportacao(args.exportacao), args.ano, vinculos, args.prefixo, args.autor_bot, args.timezone, args.antes_epoch_ms)
        args.diretorio.mkdir(mode=0o700, parents=True, exist_ok=True)
        sufixo = "-candidatos" if args.indice_confirmacao else ""
        destino = args.diretorio / f"{args.grupo}-{args.ano}{sufixo}.json"
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=args.diretorio, delete=False) as f:
            temporario = Path(f.name)
            try:
                json.dump(cartao, f, ensure_ascii=False, separators=(",", ":"))
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
                f.close()
                os.replace(temporario, destino)
            finally:
                temporario.unlink(missing_ok=True)
    except (OSError, ValueError, KeyError, TypeError, ZoneInfoNotFoundError, zipfile.BadZipFile):
        parser.exit(1, "Falha na importação. Verifique a exportação, o ano e os vínculos autorizados.\n")
    print("Cartão agregado gravado, sem armazenar conteúdo de mensagens.")


if __name__ == "__main__":
    main()
