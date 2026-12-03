from ..fs.erros import FSError


class ProcessoError(FSError):
    """Erro do gerenciador de processos (o shell mostra a mensagem ao usuário)."""
