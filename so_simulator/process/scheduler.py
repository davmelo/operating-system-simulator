"""Políticas de escalonamento da CPU.

Todas escolhem a próxima thread pronta pelo menor valor de `chave`. O que muda é:
  usa_nivel : respeita a prioridade do processo (menor número = mais prioritário);
  quantum   : fatia de tempo (Round-Robin) dentro do mesmo nível;
  preempta  : uma thread mais prioritária que fica PRONTA tira a CPU da que está executando.

Priority_RR (a do enunciado) = filas de prioridade + Round-Robin com quantum em cada fila.
"""
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Politica:
    nome: str
    usa_nivel: bool
    quantum: bool
    preempta: bool
    sjf: bool = False
    descricao: str = ""

    def chave(self, task):
        nivel = task.pcb.prioridade if self.usa_nivel else 0
        return (nivel, task.restante if self.sjf else 0, task.seq)

    def sem_preempcao(self):
        return replace(self, preempta=False)


POLITICAS = {
    "priority_rr": Politica("Priority_RR", True, True, True,
                            descricao="filas de prioridade; Round-Robin com quantum em cada fila"),
    "rr": Politica("RR", False, True, False, descricao="Round-Robin puro (ignora prioridades)"),
    "fcfs": Politica("FCFS", False, False, False, descricao="ordem de chegada, sem preempção"),
    "priority": Politica("Priority", True, False, True,
                         descricao="prioridade preemptiva; FCFS dentro do mesmo nível"),
    "sjf": Politica("SJF", False, False, False, sjf=True, descricao="menor burst restante primeiro"),
}

ROTULOS = {0: "Crítica", 1: "Alta", 2: "Baixa", 3: "Muito Baixa"}


def rotulo_prioridade(p):
    return ROTULOS.get(p, "Mínima")


def obter_politica(nome):
    from .erros import ProcessoError
    chave = nome.lower().replace("-", "_")
    if chave not in POLITICAS:
        raise ProcessoError(f"algoritmo inválido: {nome} (use {', '.join(p.nome for p in POLITICAS.values())})")
    return POLITICAS[chave]
