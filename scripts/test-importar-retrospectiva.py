import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

arquivo = Path(__file__).with_name("importar-retrospectiva.py")
spec = importlib.util.spec_from_file_location("importar", arquivo)
modulo = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = modulo
spec.loader.exec_module(modulo)

TXT = """[1/1/2024, 09:00:00] Ana: antes da entrada
2/1/2025, 09:00 - Ana: segredo do grupo
3/1/2025, 09:00 - Ana: !pk cac
3/1/2025, 09:01 - Bruno: oi
3/1/2025, 09:02 - Odisseu: resposta
linha de continuação
[4/1/2026, 10:00:00] Ana: ano seguinte
"""
MAPA = {"111@c.us": {"autores": ["Ana"], "entrada": "2025-01-01"}, "222@lid": {"autores": ["Bruno"]}}


class RetrospectivaTest(unittest.TestCase):
    def test_ano_do_grupo_e_participacao_desde_entrada_ate_ano_selecionado(self):
        antigas = modulo.gerar_cartao(TXT, 2025, MAPA, bot_autores=["Odisseu"])
        atual = modulo.gerar_cartao(TXT, 2026, MAPA, bot_autores=["Odisseu"])
        self.assertEqual(antigas["grupo"], {"mensagens": 3, "diaPico": "2025-01-03",
                                           "mensagensPico": 2, "comandos": 1, "mensagensBot": 1,
                                           "mensagensPorDia": {"2025-01-02": 1, "2025-01-03": 2}})
        self.assertEqual(antigas["pessoas"]["111@c.us"]["mensagens"], 2)
        self.assertEqual(antigas["pessoas"]["111@c.us"]["diasRegistrados"], ["2025-01-02", "2025-01-03"])
        from datetime import datetime
        self.assertEqual(datetime.fromtimestamp(antigas["coberturaGrupo"]["fimEventoEpochMs"]/1000).astimezone(modulo.ZoneInfo("America/Campo_Grande")).strftime("%H:%M:%S"), "09:02:59")
        self.assertEqual(antigas["pessoas"]["111@c.us"]["mensagensDiaPicoGrupo"], 1)
        self.assertEqual(antigas["pessoas"]["222@lid"]["primeiroRegistro"], "2025-01-03")
        self.assertEqual(antigas["coberturaExportacao"]["fim"], "2025-01-03")
        self.assertEqual(atual["grupo"]["mensagens"], 1)
        self.assertEqual(atual["pessoas"]["111@c.us"]["mensagens"], 3)
        self.assertEqual(atual["pessoas"]["111@c.us"]["comandos"], 1)
        resultado = json.dumps(antigas)
        for texto in ("Ana", "Bruno", "segredo", "resposta", "porNome"):
            self.assertNotIn(texto, resultado)

    def test_corte_exclusivo_omite_minuto_ambiguo_e_eventos_automaticos(self):
        from datetime import datetime
        data = "[06/12/2026, 11:33:48] Ana: antes\n06/12/2026, 11:33 - Ana: minuto ambíguo\n[06/12/2026, 11:33:50] Ana: já no contador\n"
        active = datetime(2026, 12, 6, 11, 33, 50,
                          tzinfo=modulo.ZoneInfo("America/Campo_Grande"))
        r = modulo.gerar_cartao(data, 2026, {}, antes_epoch_ms=int(active.timestamp() * 1000))
        self.assertEqual(r["grupo"]["mensagens"], 1)
        self.assertEqual(r["coberturaGrupo"]["fimEventoEpochMs"], int(active.timestamp() * 1000) - 2000)

    def test_complementa_zip_sem_recontar_historico_ou_eventos_automaticos(self):
        from datetime import datetime
        import zipfile
        tz = modulo.ZoneInfo("America/Campo_Grande")
        corte = int(datetime(2026, 12, 6, 11, 33, 50, tzinfo=tz).timestamp()*1000)
        base = modulo.gerar_cartao("[06/12/2026, 10:00:01] Ana: histórico\n", 2026, {})
        txt = ("[06/12/2026, 10:00:01] Ana: 00001-PHOTO-antiga.jpg\n"
               "[06/12/2026, 10:10:03] Bruno: !pk cac\n"
               "[06/12/2026, 10:11:14] Bruno: arquivo\n00002-STICKER-anexo.webp\n"
               "06/12/2026, 11:33 - Bruno: 00003-PHOTO-incerta.jpg\n"
               "[06/12/2026, 11:33:50] Ana: 00004-VIDEO-jacontado.mp4\n")
        with tempfile.TemporaryDirectory() as path:
            zpath = Path(path) / "m.zip"
            with zipfile.ZipFile(zpath, "w") as z:
                z.writestr("_chat.txt", txt)
                for n in ("00001-PHOTO-antiga.jpg", "00002-STICKER-anexo.webp",
                          "00003-PHOTO-incerta.jpg", "00004-VIDEO-jacontado.mp4",
                          "00005-PHOTO-sem-referencia.jpg"):
                    z.writestr(n, b"nao interpretar estes bytes")
            r = modulo.completar_cartao(base, zpath, 2026, "America/Campo_Grande", corte)
            self.assertEqual(r["grupo"]["mensagens"], 3)
            self.assertEqual(r["grupo"]["comandos"], 1)
            self.assertEqual(r["grupo"]["midias"], {"fotos": 1, "figurinhas": 1})
            self.assertEqual(r["pessoas"], {})
            self.assertNotIn("PHOTO", json.dumps(r))
            with self.assertRaises(ValueError):
                modulo.completar_cartao(r, zpath, 2026, "America/Campo_Grande", corte)

    def test_autoria_explicita_nao_aceita_conflito(self):
        with self.assertRaises(ValueError):
            modulo.gerar_cartao(TXT, 2025, {"111@c.us": {"autores": ["Ana"]}, "222@lid": {"autores": ["Ana"]}})
        self.assertEqual(modulo.gerar_cartao(TXT, 2025, {})["pessoas"], {})
        with self.assertRaises(ValueError):
            modulo.gerar_cartao(TXT, 2023, {})

    def test_indice_confere_totais_e_nao_persiste_nomes(self):
        fonte = "[01/01/2026, 10:00:00] Ana: !ajuda\n[01/01/2026, 10:00:02] Bruno: oi\n"
        corte = 1796000000000
        card = modulo.gerar_cartao(fonte, 2026, {"111@lid": {"autores": ["Ana"]}}, timezone="UTC")
        raw = json.dumps(card).encode()
        reservas = {"111@lid": {"autores": ["Ana"]}}
        indice = modulo.montar_indice_vinculos(raw, "123@g.us", fonte, corte, "UTC", reservas=reservas)
        self.assertEqual(len(indice["entries"]), 1)
        self.assertEqual(next(iter(indice["entries"].values()))["mensagens"], 1)
        self.assertEqual(list(indice["reserved"].values()), ["111@lid"])
        self.assertNotIn("Bruno", json.dumps(indice))
        with self.assertRaises(ValueError):
            modulo.montar_indice_vinculos(raw, "123@g.us", fonte, corte, "UTC")
        with self.assertRaises(ValueError):
            modulo.montar_indice_vinculos(raw, "123@g.us", fonte.splitlines()[0], corte, "UTC", reservas=reservas)

    def test_variantes_unicas_sem_juntar_nomes_ou_reservas(self):
        fonte = ("[01/01/2026, 10:00:00] PEdro 🌊: !ajuda\n"
                 "[01/01/2026, 10:00:01] Pedro Cavalcante 🐋: oi\n"
                 "[01/01/2026, 10:00:02] ANA ✨: oi\n"
                 "[01/01/2026, 10:00:03] Ana: oi\n"
                 "[01/01/2026, 10:00:04] Bia: oi\n"
                 "[01/01/2026, 10:00:05] BIA 🌊: oi\n")
        corte = 1796000000000
        reservas = {"111@lid": {"autores": ["Bia"]}}
        card = modulo.gerar_cartao(fonte, 2026, reservas, timezone="UTC")
        x = modulo.montar_indice_vinculos(json.dumps(card).encode(), "123@g.us",
                                           fonte, corte, "UTC", reservas=reservas)
        def v(n):
            return modulo.hashlib.sha256((chr(0).join(("retro-claims-variant-v1", "123@g.us", n))).encode()).hexdigest()
        self.assertIn(x["variants"][v("pedro")], x["entries"])
        self.assertIn(x["variants"][v("pedro cavalcante")], x["entries"])
        self.assertNotEqual(x["variants"][v("pedro")], x["variants"][v("pedro cavalcante")])
        self.assertIsNone(x["variants"][v("ana")])
        self.assertIsNone(x["variants"][v("bia")])

    def test_cli_nao_sobrescreve_outro_ano(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d)
            entrada = raiz / "exportacao.txt"
            entrada.write_text(TXT)
            saida = raiz / "cards"
            for ano in ("2025", "2026"):
                subprocess.run([sys.executable, arquivo, entrada, "--grupo", "123@g.us",
                                "--ano", ano, "--diretorio", saida], check=True, capture_output=True)
            self.assertEqual({x.name for x in saida.iterdir()}, {"123@g.us-2025.json", "123@g.us-2026.json"})
            self.assertEqual(json.loads((saida / "123@g.us-2025.json").read_text())["ano"], 2025)


if __name__ == "__main__":
    unittest.main()
