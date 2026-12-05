"""Testes do memory.py e do redact.py.

Rodar da raiz do repositório:
    python3 -m unittest discover -s solution/tests -v
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

# Deixa importar memory.py e redact.py, que estão em solution/scripts.
SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
sys.path.insert(0, SCRIPTS)

import memory  # noqa: E402
from redact import redact  # noqa: E402

# Segredos FALSOS, montados por concatenação: assim o texto deste arquivo
# não parece um segredo e o ./check da raiz não reprova o próprio teste.
FAKE_GITHUB = "ghp_" + "A1b2C3d4" * 5          # 40 caracteres depois de ghp_
FAKE_ANTHROPIC = "sk-" + "ant-" + "x" * 30
FAKE_AWS = "AKIA" + "ABCDEFGHIJKLMNOP"
FAKE_PASSWORD = "hunter2-" + "naoconte"
FAKE_URL_PASS = "s3nh4" + "Secreta"
FAKE_BEARER = "eyJ" + "abc123" * 5
FAKE_KEY_BODY = "MIIEow" + "IBAAKCAQEA" * 3


class ComPastaTemporaria(unittest.TestCase):
    """Cada teste ganha um projeto vazio próprio em CLAUDE_PROJECT_DIR."""

    def setUp(self):
        self.pasta = tempfile.TemporaryDirectory()
        self.env_antigo = os.environ.get("CLAUDE_PROJECT_DIR")
        os.environ["CLAUDE_PROJECT_DIR"] = self.pasta.name
        self.arquivo = os.path.join(
            self.pasta.name, ".claude", "never-say-it-twice", "rules.jsonl"
        )

    def tearDown(self):
        if self.env_antigo is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = self.env_antigo
        self.pasta.cleanup()

    def rodar(self, *argv):
        """Chama memory.main() e devolve (código de saída, stdout, stderr)."""
        saida, erro = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(erro):
            codigo = memory.main(list(argv))
        return codigo, saida.getvalue().strip(), erro.getvalue()

    def ler_regras(self):
        with open(self.arquivo, encoding="utf-8") as arquivo:
            return [json.loads(linha) for linha in arquivo if linha.strip()]

    def ler_bruto(self):
        """O arquivo como está no disco, sem interpretar o JSON."""
        with open(self.arquivo, encoding="utf-8") as arquivo:
            return arquivo.read()


class TestAdd(ComPastaTemporaria):

    def test_add_grava_uma_regra_completa(self):
        codigo, rule_id, _ = self.rodar(
            "add", "--rule", "Não mexer em src/legacy",
            "--why", "vai ser reescrito no redesign",
            "--who", "Ana", "--source", "deixa o legacy quieto até o redesign",
            "--paths", "src/legacy/**, docs/*.md",
            "--expires", "branch_merged:redesign",
            "--enforce", r"rm\s+src/legacy",
        )
        self.assertEqual(codigo, 0)
        regras = self.ler_regras()
        self.assertEqual(len(regras), 1)
        regra = regras[0]
        self.assertEqual(regra["id"], rule_id)
        self.assertTrue(rule_id.startswith("r-"))
        self.assertEqual(regra["rule"], "Não mexer em src/legacy")
        self.assertEqual(regra["who"], "Ana")
        self.assertEqual(regra["paths"], ["src/legacy/**", "docs/*.md"])
        self.assertEqual(regra["expires"], {"type": "branch_merged", "value": "redesign"})
        self.assertEqual(regra["enforce"], r"rm\s+src/legacy")
        self.assertEqual(regra["status"], "active")
        self.assertEqual(regra["violations"], 0)
        self.assertTrue(regra["when"].endswith("+00:00"))  # UTC

    def test_add_sem_paths_e_global_e_who_vazio_usa_git(self):
        self.rodar("add", "--rule", "r", "--why", "w")
        regra = self.ler_regras()[0]
        self.assertEqual(regra["paths"], [])
        self.assertIsNone(regra["expires"])
        self.assertIsNone(regra["enforce"])
        self.assertEqual(regra["who"], memory.git_user_name())
        self.assertTrue(regra["who"])

    def test_add_acrescenta_sem_apagar(self):
        self.rodar("add", "--rule", "um", "--why", "w")
        self.rodar("add", "--rule", "dois", "--why", "w")
        self.assertEqual([r["rule"] for r in self.ler_regras()], ["um", "dois"])

    def test_expires_invalido_nao_grava(self):
        for ruim in ("date:2026-13-40", "lua_cheia:sim", "date", "file_missing:"):
            codigo, _, erro = self.rodar("add", "--rule", "r", "--why", "w", "--expires", ruim)
            self.assertEqual(codigo, 1, ruim)
            self.assertIn("erro", erro)
        self.assertFalse(os.path.exists(self.arquivo))

    def test_enforce_invalido_nao_grava(self):
        codigo, _, _ = self.rodar("add", "--rule", "r", "--why", "w", "--enforce", "rm (")
        self.assertEqual(codigo, 1)
        self.assertFalse(os.path.exists(self.arquivo))


class TestSupersedeERetire(ComPastaTemporaria):

    def test_supersede_marca_a_antiga_e_nao_apaga(self):
        _, antiga_id, _ = self.rodar("add", "--rule", "usar tabs", "--why", "padrão antigo")
        codigo, nova_id, _ = self.rodar(
            "supersede", antiga_id, "--rule", "usar 4 espaços", "--why", "time decidiu"
        )
        self.assertEqual(codigo, 0)
        regras = {r["id"]: r for r in self.ler_regras()}
        self.assertEqual(len(regras), 2)  # nada foi apagado
        self.assertEqual(regras[antiga_id]["status"], "superseded")
        self.assertEqual(regras[antiga_id]["superseded_by"], nova_id)
        self.assertEqual(regras[antiga_id]["rule"], "usar tabs")
        self.assertEqual(regras[nova_id]["status"], "active")
        self.assertEqual(regras[nova_id]["supersedes"], antiga_id)

    def test_supersede_de_id_inexistente_falha(self):
        self.rodar("add", "--rule", "r", "--why", "w")
        codigo, _, erro = self.rodar("supersede", "r-naoexiste", "--rule", "x", "--why", "y")
        self.assertEqual(codigo, 1)
        self.assertIn("r-naoexiste", erro)
        self.assertEqual(len(self.ler_regras()), 1)

    def test_supersede_de_regra_ja_trocada_falha(self):
        _, antiga_id, _ = self.rodar("add", "--rule", "r", "--why", "w")
        self.rodar("supersede", antiga_id, "--rule", "r2", "--why", "w")
        codigo, _, _ = self.rodar("supersede", antiga_id, "--rule", "r3", "--why", "w")
        self.assertEqual(codigo, 1)

    def test_retire_guarda_motivo(self):
        _, rule_id, _ = self.rodar("add", "--rule", "r", "--why", "w")
        codigo, _, _ = self.rodar("retire", rule_id, "--reason", "o redesign foi lançado")
        self.assertEqual(codigo, 0)
        regra = self.ler_regras()[0]
        self.assertEqual(regra["status"], "retired")
        self.assertEqual(regra["retired_reason"], "o redesign foi lançado")
        self.assertIn("retired_at", regra)

    def test_list_mostra_so_ativas_e_all_mostra_todas(self):
        _, um, _ = self.rodar("add", "--rule", "regra um", "--why", "w")
        self.rodar("add", "--rule", "regra dois", "--why", "w")
        self.rodar("retire", um, "--reason", "acabou")
        _, saida, _ = self.rodar("list")
        self.assertNotIn("regra um", saida)
        self.assertIn("regra dois", saida)
        _, saida, _ = self.rodar("list", "--all")
        self.assertIn("regra um", saida)
        self.assertIn("retired", saida)


class TestSegredosNuncaVaoParaODisco(ComPastaTemporaria):
    """O teste mais importante: nenhum segredo pode ser gravado."""

    def test_token_falso_em_todos_os_campos_nao_chega_ao_disco(self):
        url = "https://" + "admin:" + FAKE_URL_PASS + "@db.exemplo.com/app"
        _, rule_id, _ = self.rodar(
            "add",
            "--rule", f"Usar o token {FAKE_GITHUB} só em CI",
            "--why", f"a chave {FAKE_ANTHROPIC} é da conta paga",
            "--who", f"Ana {FAKE_AWS}",
            "--source", f"API_KEY={FAKE_PASSWORD} e o banco em {url}",
            "--paths", f"src/{FAKE_GITHUB}/**",
            "--expires", f"file_missing:{FAKE_GITHUB}.txt",
            "--enforce", f"curl .*{FAKE_ANTHROPIC}",
        )
        self.rodar("retire", rule_id, "--reason", f"SENHA={FAKE_PASSWORD}")

        bruto = self.ler_bruto()
        for segredo in (FAKE_GITHUB, FAKE_ANTHROPIC, FAKE_AWS, FAKE_PASSWORD, FAKE_URL_PASS):
            self.assertNotIn(segredo, bruto)
        self.assertIn("[REDACTED]", bruto)
        # O resto do texto continua útil.
        self.assertIn("só em CI", bruto)
        self.assertIn("db.exemplo.com", bruto)

    def test_supersede_tambem_redige(self):
        _, antiga, _ = self.rodar("add", "--rule", "r", "--why", "w")
        self.rodar("supersede", antiga, "--rule", "r2", "--why", f"TOKEN={FAKE_PASSWORD}")
        self.assertNotIn(FAKE_PASSWORD, self.ler_bruto())

    def test_cli_de_verdade_nao_grava_segredo(self):
        """Roda o script como a pessoa rodaria, em outro processo."""
        env = dict(os.environ, CLAUDE_PROJECT_DIR=self.pasta.name)
        script = os.path.join(SCRIPTS, "memory.py")
        resultado = subprocess.run(
            [sys.executable, script, "add", "--rule", f"token {FAKE_GITHUB}", "--why", "w"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        self.assertNotIn(FAKE_GITHUB, self.ler_bruto())
        lista = subprocess.run(
            [sys.executable, script, "list"], capture_output=True, text=True, env=env
        )
        self.assertIn("[REDACTED]", lista.stdout)


class TestRedact(unittest.TestCase):
    """redact() sozinha, padrão por padrão."""

    def assertSome(self, texto, segredo):
        limpo = redact(texto)
        self.assertNotIn(segredo, limpo)
        self.assertIn("[REDACTED]", limpo)
        return limpo

    def test_tokens_conhecidos(self):
        for segredo in (
            FAKE_GITHUB,
            FAKE_ANTHROPIC,
            FAKE_AWS,
            "github_pat_" + "B" * 40,
            "npm_" + "c" * 36,
            "xoxb-" + "1234567890-abc",
        ):
            self.assertSome(f"usar {segredo} aqui", segredo)

    def test_bearer_mantem_a_palavra(self):
        limpo = self.assertSome(f"Authorization: Bearer {FAKE_BEARER}", FAKE_BEARER)
        self.assertIn("Bearer [REDACTED]", limpo)

    def test_chave_privada_inteira(self):
        bloco = (
            "-----BEGIN RSA " + "PRIVATE KEY-----\n" + FAKE_KEY_BODY
            + "\n-----END RSA " + "PRIVATE KEY-----"
        )
        limpo = self.assertSome(f"antes\n{bloco}\ndepois", FAKE_KEY_BODY)
        self.assertEqual(limpo, "antes\n[REDACTED]\ndepois")

    def test_chave_privada_cortada(self):
        self.assertSome("-----BEGIN " + "PRIVATE KEY-----\n" + FAKE_KEY_BODY, FAKE_KEY_BODY)

    def test_url_com_usuario_e_senha(self):
        url = "postgres://" + "app:" + FAKE_URL_PASS + "@localhost:5432/db"
        limpo = self.assertSome(url, FAKE_URL_PASS)
        self.assertEqual(limpo, "postgres://[REDACTED]@localhost:5432/db")

    def test_atribuicoes(self):
        for texto in (
            f"SENHA={FAKE_PASSWORD}",
            f"DB_PASSWORD = {FAKE_PASSWORD}",
            f"export GITHUB_TOKEN='{FAKE_PASSWORD}'",
            f'"api_key": "{FAKE_PASSWORD}"',
            f"client_secret: {FAKE_PASSWORD}",
        ):
            limpo = self.assertSome(texto, FAKE_PASSWORD)
            self.assertNotIn("naoconte", limpo, texto)

    def test_texto_normal_nao_muda(self):
        texto = "Não mexer em src/legacy até o redesign; ver https://exemplo.com/docs"
        self.assertEqual(redact(texto), texto)

    def test_none(self):
        self.assertIsNone(redact(None))


if __name__ == "__main__":
    unittest.main()
