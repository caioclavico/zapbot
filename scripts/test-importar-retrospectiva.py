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
                                           "mensagensPico": 2, "comandos": 1, "mensagensBot": 1})
        self.assertEqual(antigas["pessoas"]["111@c.us"]["mensagens"], 2)
        self.assertEqual(antigas["pessoas"]["111@c.us"]["mensagensDiaPicoGrupo"], 1)
        self.assertEqual(antigas["pessoas"]["222@lid"]["primeiroRegistro"], "2025-01-03")
        self.assertEqual(antigas["coberturaExportacao"]["fim"], "2025-01-03")
        self.assertEqual(atual["grupo"]["mensagens"], 1)
        self.assertEqual(atual["pessoas"]["111@c.us"]["mensagens"], 3)
        self.assertEqual(atual["pessoas"]["111@c.us"]["comandos"], 1)
        resultado = json.dumps(antigas)
        for texto in ("Ana", "Bruno", "segredo", "resposta", "porNome"):
            self.assertNotIn(texto, resultado)

    def test_autoria_explicita_nao_aceita_conflito(self):
        with self.assertRaises(ValueError):
            modulo.gerar_cartao(TXT, 2025, {"111@c.us": {"autores": ["Ana"]}, "222@lid": {"autores": ["Ana"]}})
        self.assertEqual(modulo.gerar_cartao(TXT, 2025, {})["pessoas"], {})
        with self.assertRaises(ValueError):
            modulo.gerar_cartao(TXT, 2023, {})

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
