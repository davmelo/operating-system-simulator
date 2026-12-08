"""Ponte para rodar o simulador no navegador (Pyodide / WebAssembly).

A página chama iniciar() uma vez e depois executar(linha) para cada comando digitado;
executar() devolve o texto que o terminal imprimiria. Não usa nada além da biblioteca padrão.
"""
import builtins
import contextlib
import io
import shlex

from .__main__ import criar_parser, montar
from .fs.erros import FSError

_shell = None


def _sem_input(prompt=""):
    # no navegador não há stdin interativo: pedidos de senha precisam vir na linha de comando
    raise FSError("no navegador informe a senha na linha de comando (ex.: login --user ana --password SENHA)")


def iniciar(argv=""):
    """(Re)cria o simulador com as mesmas opções da linha de comando. Devolve a mensagem inicial."""
    global _shell
    builtins.input = _sem_input
    erro = io.StringIO()
    try:
        with contextlib.redirect_stderr(erro):               # argparse escreve o erro em stderr e dá exit
            args = criar_parser().parse_args(shlex.split(argv))
    except SystemExit:
        linhas = [l for l in erro.getvalue().splitlines() if l.strip()]
        raise ValueError(linhas[-1] if linhas else "opções inválidas")
    _shell, boas_vindas = montar(args)
    return boas_vindas


def prompt():
    return _shell.prompt()


def executar(linha):
    """Executa uma linha de comando e devolve (texto_de_saída)."""
    if _shell is None:
        iniciar()
    saida = io.StringIO()
    with contextlib.redirect_stdout(saida):
        if linha.strip() == "exit":
            print("Para reiniciar o simulador use o botão 'Reiniciar' (ou recarregue a página).")
        else:
            _shell.executar(linha)
    return saida.getvalue()
