import builtins
import hashlib
import unittest
import zipfile
from pathlib import Path

from so_simulator import web
from so_simulator.security.security import _pbkdf2_python, pbkdf2

RAIZ = Path(__file__).resolve().parent.parent


class TestPonteWeb(unittest.TestCase):
    def setUp(self):
        self._input = builtins.input

    def tearDown(self):
        builtins.input = self._input

    def test_iniciar_e_executar_devolvem_texto(self):
        boas_vindas = web.iniciar("--raid 5 --disks 3 --io-algo sstf")
        self.assertIn("RAID 5 (3 Discos Físicos", boas_vindas)
        self.assertTrue(web.prompt().startswith("root@so-simulator:/"))
        self.assertEqual(web.executar("mkdir /dados"), "")
        saida = web.executar("write_file /dados/p.csv --size 8KB --teste-falha")
        self.assertIn("[PARIDADE : XOR(Bloco 02, Bloco 03)]", saida)
        self.assertIn("Reconstrução [OK]", saida)
        self.assertIn("desconhecido", web.executar("comando_que_nao_existe"))

    def test_exit_nao_derruba_a_pagina(self):
        web.iniciar("")
        self.assertIn("Reiniciar", web.executar("exit"))

    def test_senha_precisa_vir_na_linha_de_comando(self):
        web.iniciar("")
        self.assertIn("informe a senha na linha de comando", web.executar("login --user root"))
        self.assertIn("Autenticado", web.executar("login --user root --password root"))

    def test_opcoes_invalidas_viram_erro_legivel(self):
        with self.assertRaises(ValueError) as ctx:
            web.iniciar("--raid 9")
        self.assertIn("--raid", str(ctx.exception))
        web.iniciar("")                                       # e dá para reiniciar normalmente

    def test_reiniciar_zera_o_estado(self):
        web.iniciar("")
        web.executar("mkdir /a")
        self.assertIn("a", web.executar("ls /"))
        web.iniciar("")
        self.assertNotIn("a", web.executar("ls /").replace("Diretório", ""))


class TestPbkdf2(unittest.TestCase):
    def test_versao_em_python_puro_igual_ao_hashlib(self):
        for iteracoes, dklen in ((1, 32), (10, 32), (500, 64), (7, 20)):
            self.assertEqual(_pbkdf2_python(b"senha", b"sal", iteracoes, dklen),
                             hashlib.pbkdf2_hmac("sha256", b"senha", b"sal", iteracoes, dklen))

    def test_usa_hashlib_quando_existe(self):
        self.assertEqual(pbkdf2(b"x", b"y", 3), hashlib.pbkdf2_hmac("sha256", b"x", b"y", 3, 32))

    def test_sem_pbkdf2_hmac_usa_fallback_com_menos_iteracoes(self):
        original = hashlib.pbkdf2_hmac
        try:
            del hashlib.pbkdf2_hmac                           # simula o Pyodide
            self.assertEqual(pbkdf2(b"x", b"y"), _pbkdf2_python(b"x", b"y", 2_000, 32))
        finally:
            hashlib.pbkdf2_hmac = original


class TestBuildWeb(unittest.TestCase):
    def test_zip_contem_o_pacote_e_a_ponte(self):
        import build_web
        destino = RAIZ / "web" / "_teste.zip"
        try:
            build_web.gerar_zip(destino)
            nomes = zipfile.ZipFile(destino).namelist()
        finally:
            destino.unlink(missing_ok=True)
        for esperado in ("so_simulator/web.py", "so_simulator/__main__.py", "so_simulator/process/process.py",
                         "so_simulator/memory/memory.py", "so_simulator/security/security.py"):
            self.assertIn(esperado, nomes)
        self.assertFalse(any("__pycache__" in n or n.endswith(".pyc") for n in nomes))

    def test_pagina_aponta_para_o_pacote(self):
        html = (RAIZ / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("so_simulator.zip", html)
        self.assertIn("pyodide", html)


if __name__ == "__main__":
    unittest.main()
