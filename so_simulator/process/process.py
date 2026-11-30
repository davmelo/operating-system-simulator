"""Gerenciamento de processos e concorrência.

Modelo
------
* PCB (processo) contém uma ou mais Tasks (threads). A thread principal ('main') carrega o burst
  informado na criação; `create_thread` acrescenta threads. A CPU é escalonada entre as threads.
* Estados: NOVO -> PRONTO -> EXECUTANDO -> BLOQUEADO -> CONCLUÍDO (o do processo é derivado
  dos estados das threads).
* Tempo discreto de 1 ms. Um "instante" de syscall/mutex é medido em ms de CPU JÁ consumidos
  pela thread (ex.: 'read_disk at 3ms' dispara depois que a thread executou 3 ms).
* A cada ms executado a thread faz uma referência à memória virtual (paginação da Etapa 4);
  syscalls de disco geram requisições reais na camada de E/S (Etapa 2);
  as permissões vêm do SecurityManager (Etapa 3).
"""
import itertools
import math
import random
import re
from dataclasses import dataclass

from ..memory.util import kb, mb
from .erros import ProcessoError
from .scheduler import POLITICAS, obter_politica, rotulo_prioridade

NOVO, PRONTO, EXECUTANDO, BLOQUEADO, CONCLUIDO = "NOVO", "PRONTO", "EXECUTANDO", "BLOQUEADO", "CONCLUÍDO"
LIMITE_TICKS = 200_000
TAM_PADRAO = {"normal": 32 * 1024, "critical": 512 * 1024}
DESC_SYSCALL = {                       # nome -> (descrição da instrução, rótulo do bloqueio)
    "read_disk": ("leitura de disco", "E/S de Disco"),
    "write_disk": ("escrita em disco", "E/S de Disco"),
    "network": ("acesso à rede", "E/S de Rede"),
    "sleep": ("espera (sleep)", "Espera"),
}


# ---------------------------------------------------------------- entradas do usuário
def parse_ms(txt, campo="tempo"):
    m = re.fullmatch(r"\s*(\d+)\s*(?:ms)?\s*", str(txt), re.I)
    if not m:
        raise ProcessoError(f"{campo} inválido: '{txt}' (use milissegundos inteiros, ex.: 8ms)")
    return int(m[1])


@dataclass
class Syscall:
    nome: str
    at: int
    duracao: int
    aleatoria: bool = False
    feita: bool = False

    @property
    def descricao(self):
        return DESC_SYSCALL.get(self.nome, (f"syscall {self.nome}", f"E/S ({self.nome})"))


@dataclass
class MutexOp:
    mutex: str
    at: int
    hold: int
    fase: str = "pendente"          # pendente -> segurando -> liberado
    libera_em: int = 0              # tempo de CPU da thread em que o mutex é solto


_SYS = re.compile(r"\s*([a-z_][a-z0-9_]*)\s+at\s+(\d+)\s*ms\s*(?:\(\s*duration\s*:\s*(\d+)\s*ms\s*\))?\s*", re.I)
_RND = re.compile(r"\s*random\s*(?:\(\s*duration\s*:\s*(\d+)\s*ms\s*\))?\s*", re.I)
_MTX = re.compile(r"\s*(\S+)\s+at\s+(\d+)\s*ms\s+hold\s+(\d+)\s*ms\s*", re.I)


def parse_syscall(txt, burst, rng):
    if m := _RND.fullmatch(txt):
        if burst < 2:
            raise ProcessoError("burst muito curto (mínimo 2ms) para um evento aleatório de E/S")
        # o instante e a duração são sorteados já na criação (semente fixa => reproduzível),
        # mas só são revelados quando o evento dispara
        return Syscall("read_disk", rng.randint(1, burst - 1), int(m[1]) if m[1] else rng.randint(2, 5), True)
    if m := _SYS.fullmatch(txt):
        at = int(m[2])
        if at >= burst:
            raise ProcessoError(f"syscall em t={at}ms está fora do burst ({burst}ms): use um instante menor")
        return Syscall(m[1].lower(), at, int(m[3]) if m[3] else 3)
    raise ProcessoError(f'syscall inválida: "{txt}" (use "read_disk at 3ms (duration: 4ms)" ou "random")')


def parse_mutex(txt, burst):
    m = _MTX.fullmatch(txt)
    if not m:
        raise ProcessoError(f'mutex inválido: "{txt}" (use "Buffer_Video at 1ms hold 2ms")')
    at, hold = int(m[2]), int(m[3])
    if at >= burst:
        raise ProcessoError(f"acesso ao mutex em t={at}ms está fora do burst ({burst}ms)")
    if hold < 1:
        raise ProcessoError("o tempo de retenção do mutex deve ser de pelo menos 1ms")
    return MutexOp(m[1], at, hold)


def parse_refs(txt):
    """'2,7w,4' -> [(2, False), (7, True), (4, False)]   (w = escrita)."""
    refs = []
    for tok in str(txt).split(","):
        m = re.fullmatch(r"\s*(\d+)\s*([wW]?)\s*", tok)
        if not m:
            raise ProcessoError(f"referência inválida: '{tok}' (use ex.: --refs 2,7,4w)")
        refs.append((int(m[1]), bool(m[2])))
    return refs


# ---------------------------------------------------------------- modelos
class Task:
    """Thread: unidade que recebe a CPU."""

    def __init__(self, pcb, nome, burst, syscalls, mops, refs, semente):
        self.pcb, self.nome, self.burst = pcb, nome, burst
        self.syscalls, self.mops, self.refs = syscalls, mops, refs
        self.semente = semente
        self.reiniciar()

    def reiniciar(self):
        self.restante, self.cpu = self.burst, 0
        self.estado = NOVO
        self.bloq = None
        self.seq = 0
        self.espera = self.bloqueado = 0
        self.primeira = self.fim = None
        self.rng = random.Random(self.semente)
        self.ref_i, self.ultima = 0, None
        for sc in self.syscalls:
            sc.feita = False
        for op in self.mops:
            op.fase, op.libera_em = "pendente", 0

    def proxima_pagina(self, n):
        if self.refs:
            pg, esc = self.refs[self.ref_i % len(self.refs)]
            self.ref_i += 1
            return pg, esc
        r = self.rng
        if self.ultima is None or r.random() < 0.4:
            pg = r.randrange(n)
        else:
            pg = (self.ultima + r.choice((-1, 0, 1))) % n
        self.ultima = pg
        return pg, r.random() < 0.25

    @property
    def rotulo(self):
        return f"PID {self.pcb.pid}/{self.nome}" if len(self.pcb.tasks) > 1 else f"PID {self.pcb.pid}"


class PCB:
    def __init__(self, pid, nome, tipo, prioridade, chegada, dono, tamanho):
        self.pid, self.nome, self.tipo = pid, nome, tipo
        self.prioridade, self.chegada, self.dono, self.tamanho = prioridade, chegada, dono, tamanho
        self.tasks = []
        self.reiniciar()

    def reiniciar(self):
        self.estado = NOVO
        self.hist = []                       # (t, de, para, motivo)
        self.espera = self.bloqueado = 0
        self.fim = self.primeira = None
        self.faltas = self.refs = self.trocas = 0

    @property
    def burst(self):
        return sum(t.burst for t in self.tasks)

    @property
    def cpu(self):
        return sum(t.cpu for t in self.tasks)


class Mutex:
    def __init__(self, nome):
        self.nome, self.dono = nome, None
        self.fila = []                       # [(task, op)] em ordem de chegada
        self.aquisicoes = self.contencoes = 0

    def reiniciar(self):
        self.dono, self.fila = None, []
        self.aquisicoes = self.contencoes = 0


@dataclass
class Evento:
    t: int
    tipo: str
    linhas: list
    tl: bool = True                           # aparece na linha do tempo do `schedule`
    pid: int | None = None
    grupo: str | None = None                  # cabeçalho no `run_simulation`


class Tick:
    """Registro de 1 ms de CPU."""

    def __init__(self, t0):
        self.t0, self.t1 = t0, t0 + 1
        self.task = None                      # None = CPU ociosa
        self.eventos, self.mem, self.motivo, self.despacho, self.ociosa_por = [], None, None, None, ""


# ---------------------------------------------------------------- gerenciador
class ProcessManager:
    def __init__(self, mm, es=None, seguranca=None, semente=1):
        self.mm, self.es, self.seg, self.semente = mm, es, seguranca, semente
        if not mm.procs:
            mm.prox_pid = max(mm.prox_pid, 101)
        self.pcbs, self.mutexes = {}, {}
        self.politica, self.quantum = POLITICAS["priority_rr"], 2
        self.disco_usado = False
        self.reiniciar()

    # ------------------------------------------------------------ estado da simulação
    def reiniciar(self):
        """Volta ao instante 0: todos os processos reiniciam do zero (memória fria)."""
        self.t, self.corrente, self.fatia, self.ultimo = 0, None, 0, None
        self.trocas = self.ocupado = self.ocioso = 0
        self.faltas = self.n_syscalls = self.n_bloq_mutex = 0
        self.es_pend, self.recs = [], []
        self._seq = itertools.count(1)
        self.mm_base = self.mm.agora            # o relógio da memória nunca anda para trás
        for m in self.mutexes.values():
            m.reiniciar()
        for pcb in self.pcbs.values():
            mp = self.mm.procs.get(pcb.pid)
            if mp and pcb.tipo == "normal":
                self.mm.liberar_paginas(mp)
            pcb.reiniciar()
            for task in pcb.tasks:
                task.reiniciar()
        for pcb in sorted(self.pcbs.values(), key=lambda p: p.pid):
            if pcb.chegada <= 0:
                self._admitir(pcb, 0)

    def _tasks(self):
        return [x for p in self.pcbs.values() for x in p.tasks]

    def _prontas(self):
        return [x for x in self._tasks() if x.estado == PRONTO]

    @staticmethod
    def _derivado(pcb):
        est = [x.estado for x in pcb.tasks]
        if est and all(e == CONCLUIDO for e in est):
            return CONCLUIDO
        for e in (EXECUTANDO, PRONTO, BLOQUEADO):
            if e in est:
                return e
        return NOVO

    def _set(self, task, estado, t, motivo=""):
        task.estado = estado
        if estado == PRONTO:
            task.seq = next(self._seq)
        pcb = task.pcb
        novo = self._derivado(pcb)
        if novo != pcb.estado:
            if pcb.hist and pcb.hist[-1][0] == t and pcb.hist[-1][1] == novo and pcb.hist[-1][2] == pcb.estado:
                pcb.hist.pop()                       # vai-e-volta no mesmo instante (troca de thread): sem ruído
            else:
                pcb.hist.append((t, pcb.estado, novo, motivo))
            pcb.estado = novo

    def _admitir(self, pcb, t, rec=None):
        for task in pcb.tasks:
            self._set(task, PRONTO, t, f"admitido na Fila P{pcb.prioridade}")
        if rec is not None and t > 0:
            rec.eventos.append(Evento(t, "admissao", [
                f"PID {pcb.pid} ({pcb.nome}) chega ao sistema: NOVO -> PRONTO (Fila P{pcb.prioridade})."],
                pid=pcb.pid))

    # ------------------------------------------------------------ segurança (Etapa 3)
    def exigir_root(self):
        if self.seg:
            self.seg.require_root()

    def _autorizar(self, pcb, acao):
        self.mm._autorizar(self.mm.procs[pcb.pid], acao)

    # ------------------------------------------------------------ criação
    def buscar(self, ref):
        ref = str(ref)
        if ref.isdigit() and int(ref) in self.pcbs:
            return self.pcbs[int(ref)]
        for p in self.pcbs.values():
            if p.nome == ref:
                return p
        raise ProcessoError(f"processo não encontrado: {ref}")

    def criar(self, nome, burst=None, prioridade=None, tipo="normal", syscalls=(), tamanho=None,
              chegada=0, refs=None, legado=False):
        """Cria o processo na memória (Etapa 4) + o PCB com a thread principal."""
        if tipo not in ("critical", "normal"):
            raise ProcessoError("tipo inválido (use critical ou normal)")
        if any(p.nome == nome for p in self.mm.procs.values()):
            raise ProcessoError(f"já existe um processo chamado '{nome}'")
        burst = 10 if burst is None else burst
        prioridade = (1 if tipo == "critical" else 2) if prioridade is None else prioridade
        if burst < 1:
            raise ProcessoError("o burst deve ser de pelo menos 1ms")
        if not 0 <= prioridade <= 9:
            raise ProcessoError("prioridade deve estar entre 0 (maior) e 9 (menor)")
        tamanho = tamanho or TAM_PADRAO[tipo]
        rng = random.Random(f"{self.semente}:{nome}:main")
        scs = sorted((parse_syscall(s, burst, rng) for s in syscalls), key=lambda s: s.at)
        lista_refs = parse_refs(refs) if refs else None
        if lista_refs and tipo == "normal":
            n = math.ceil(tamanho / self.mm.tamanho_pagina)
            if any(p >= n for p, _ in lista_refs):
                raise ProcessoError(f"referência fora do processo (ele tem {n} páginas: 0 a {n - 1})")
        mp = self.mm.criar_processo(nome, tamanho, tipo, verbose=legado)        # pode falhar: nada é criado
        pcb = PCB(mp.pid, nome, tipo, prioridade, chegada, mp.dono, tamanho)
        pcb.tasks.append(Task(pcb, "main", burst, scs, [], lista_refs, f"{self.semente}:{nome}:main:refs"))
        self.pcbs[pcb.pid] = pcb
        if chegada <= self.t:
            self._admitir(pcb, self.t)
        self._relatar_criacao(pcb, mp, scs, legado)
        return pcb

    def _relatar_criacao(self, pcb, mp, scs, legado):
        rot = rotulo_prioridade(pcb.prioridade)
        if legado:
            print(f"[PROCESSOS] PCB criado: burst padrão {pcb.burst}ms | Prioridade: {pcb.prioridade} ({rot}) "
                  f"| Estado Inicial: {pcb.estado}")
            return
        print(f"[CRIAÇÃO DE PROCESSO] PID: {pcb.pid} | Nome: {pcb.nome} | Prioridade: {pcb.prioridade} ({rot})")
        if pcb.tipo == "critical":
            seg = mp.segmento
            print(f"Alocação     : Área Reservada (contígua, sem paginação): [{mb(seg.inicio)} até "
                  f"{mb(seg.fim)}] ({kb(seg.tamanho)})")
        else:
            print(f"Alocação     : Memória Virtual Paginada (Tabela de Páginas criada) - {mp.paginas} "
                  f"página(s) de {kb(self.mm.tamanho_pagina)}")
        print("Syscall/I/O  : " + self._descrever_syscalls(scs))
        print(f"Burst        : {pcb.burst}ms | Tipo: {pcb.tipo} | Dono: {pcb.dono}")
        if pcb.estado == NOVO:
            print(f"Estado Inicial: NOVO (chega em t={pcb.chegada}ms)")
        else:
            print("Estado Inicial: PRONTO")

    @staticmethod
    def _descrever_syscalls(scs):
        if not scs:
            return "Nenhuma"
        linhas = [("Evento Aleatório Habilitado" if s.aleatoria else
                   f"Agendada para t={s.at}ms (Duração do Bloqueio: {s.duracao}ms)"
                   + ("" if s.nome == "read_disk" else f" [{s.nome}]")) for s in scs]
        return ("\n" + " " * 15).join(linhas)

    def criar_thread(self, ref, nome, burst, syscalls=(), mutexes=(), refs=None):
        pcb = self.buscar(ref)
        self._autorizar(pcb, "criar thread em")
        if pcb.estado == CONCLUIDO:
            raise ProcessoError(f"o processo '{pcb.nome}' já foi concluído")
        if any(x.nome == nome for x in pcb.tasks):
            raise ProcessoError(f"já existe a thread '{nome}' em '{pcb.nome}'")
        if burst < 1:
            raise ProcessoError("o burst deve ser de pelo menos 1ms")
        rng = random.Random(f"{self.semente}:{pcb.nome}:{nome}")
        scs = sorted((parse_syscall(s, burst, rng) for s in syscalls), key=lambda s: s.at)
        ops = sorted((parse_mutex(m, burst) for m in mutexes), key=lambda o: o.at)
        for i, a in enumerate(ops):                  # a mesma thread não pode pedir o mutex que já segura
            for b in ops[i + 1:]:
                if a.mutex == b.mutex and b.at < a.at + a.hold:
                    raise ProcessoError(f"acessos sobrepostos ao mutex '{a.mutex}' na mesma thread (auto-deadlock)")
        lista_refs = parse_refs(refs) if refs else None
        mp = self.mm.procs[pcb.pid]
        if lista_refs and pcb.tipo == "normal" and any(p >= mp.paginas for p, _ in lista_refs):
            raise ProcessoError(f"referência fora do processo (ele tem {mp.paginas} páginas)")
        task = Task(pcb, nome, burst, scs, ops, lista_refs, f"{self.semente}:{pcb.nome}:{nome}:refs")
        pcb.tasks.append(task)
        novos = [o.mutex for o in ops if o.mutex not in self.mutexes]
        for nm in novos:
            self.mutexes[nm] = Mutex(nm)
        if pcb.estado != NOVO:
            self._set(task, PRONTO, self.t, f"thread {nome} criada")
        print(f"[CRIAÇÃO DE THREAD] {nome} (PID {pcb.pid}) | Burst: {burst}ms | Prioridade herdada: "
              f"{pcb.prioridade} ({rotulo_prioridade(pcb.prioridade)})")
        for op in ops:
            print(f"Região Crítica: Mutex '{op.mutex}' em t={op.at}ms de CPU (retém por {op.hold}ms)"
                  + (" [mutex criado]" if op.mutex in novos else ""))
        for s in scs:
            print("Syscall/I/O  : " + self._descrever_syscalls([s]))
        print(f"Estado Inicial: {task.estado}")
        return task

    def encerrar(self, ref):
        """terminate_process: remove o PCB (e suas threads) e depois a memória do processo."""
        try:
            pcb = self.buscar(ref)
        except ProcessoError:
            self.mm.encerrar(ref)                # processo só da memória (sem PCB)
            return
        self._autorizar(pcb, "encerrar")
        soltos = 0
        for task in pcb.tasks:
            for op in task.mops:
                if op.fase == "segurando":
                    self._soltar(self.mutexes[op.mutex], task, op, self.t, None, auto=True, silencioso=True)
                    soltos += 1
            for m in self.mutexes.values():
                m.fila = [(x, o) for x, o in m.fila if x is not task]
            self.es_pend = [e for e in self.es_pend if e["task"] is not task]
            if self.corrente is task:
                self.corrente, self.fatia = None, 0
        del self.pcbs[pcb.pid]
        self.mm.encerrar(pcb.pid, forcar=True)
        print(f"[PROCESSOS] PCB removido: {len(pcb.tasks)} thread(s) encerrada(s), {soltos} mutex liberado(s).")

    # ------------------------------------------------------------ mutex
    def _mutex(self, nome):
        return self.mutexes.setdefault(nome, Mutex(nome))

    def _tentar_mutex(self, task, op, rec, t, pos):
        """Retorna True se adquiriu; False se a thread bloqueou."""
        m = self._mutex(op.mutex)
        grupo = f"CONCORRÊNCIA DE THREADS EM PID {task.pcb.pid}"
        cab = f"Thread {task.nome} (PID {task.pcb.pid}) tenta acessar Região Crítica ('{m.nome}')."
        if m.dono is None:
            m.dono, op.fase, op.libera_em = task, "segurando", task.cpu + op.hold
            m.aquisicoes += 1
            rec.eventos.append(Evento(t, "mutex_ok", [cab, f"Mutex [LIVRE] -> {task.nome} adquire o Mutex [BLOQUEADO]."],
                                      pid=task.pcb.pid, grupo=grupo))
            return True
        m.contencoes += 1
        self.n_bloq_mutex += 1
        m.fila.append((task, op))
        task.bloq = {"tipo": "mutex", "mutex": m.nome}
        self._set(task, BLOQUEADO, t, f"aguardando mutex '{m.nome}'")
        if self.corrente is task:
            self.corrente, self.fatia = None, 0
        rec.eventos.append(Evento(t, "mutex_bloq", [
            cab, f"Mutex [BLOQUEADO por {m.dono.nome}]!",
            f"- Mudança de Estado de {task.nome}: EXECUTANDO -> BLOQUEADO (Aguardando Mutex)."],
            tl=not pos, pid=task.pcb.pid, grupo=grupo))
        if pos:
            rec.motivo = ("mutex", m.nome, m.dono)
        return False

    def _soltar(self, m, task, op, t, rec, auto=False, silencioso=False):
        op.fase = "liberado"
        m.dono = None
        linhas = [f"Thread {task.nome} (PID {task.pcb.pid}) libera o Mutex '{m.nome}' [LIVRE]"
                  + (" (liberação automática: a thread terminou segurando o mutex)." if auto else ".")]
        if m.fila:
            w, wop = m.fila.pop(0)
            m.dono, wop.fase, wop.libera_em = w, "segurando", w.cpu + wop.hold
            m.aquisicoes += 1
            w.bloq = None
            self._set(w, PRONTO, t, f"mutex '{m.nome}' liberado")
            linhas.append(f"Thread {w.nome} (PID {w.pcb.pid}) aguardava: adquire o Mutex e passa de "
                          "BLOQUEADO -> PRONTO.")
        if rec is not None and not silencioso:
            rec.eventos.append(Evento(t, "mutex_livre", linhas, pid=task.pcb.pid,
                                      grupo=f"CONCORRÊNCIA DE THREADS EM PID {task.pcb.pid}"))

    # ------------------------------------------------------------ syscalls
    def _syscall(self, task, sc, rec, t, pos):
        sc.feita = True
        self.n_syscalls += 1
        ate = t + sc.duracao
        seq = next(self._seq)
        self.es_pend.append({"quando": ate, "seq": seq, "task": task, "sc": sc})
        task.bloq = {"tipo": "syscall", "sc": sc, "ate": ate}
        self._set(task, BLOQUEADO, t, f"syscall {sc.nome} até t={ate}ms")
        if self.corrente is task:
            self.corrente, self.fatia = None, 0
        desc, estado = sc.descricao
        if sc.aleatoria:
            linhas = [f"[SYSCALL ALEATÓRIA DETECTADA]: {task.rotulo} disparou um evento de E/S aleatório "
                      f"({sc.nome}) após {sc.at}ms de CPU!"]
        else:
            linhas = [f"[SYSCALL DETECTADA]: {task.rotulo} atingiu a instrução de {desc} agendada para "
                      f"t={sc.at}ms!"]
        linhas += [f"- Mudança de Estado: EXECUTANDO -> BLOQUEADO ({estado}).",
                   f"- Tempo de Retorno Previsto do Bloqueio: {sc.duracao}ms (Desbloqueio em t={ate}ms).",
                   "- CPU liberada -> Escalonador seleciona próximo processo da Fila de Pronto."]
        extra = self._io_real(task, sc, t)
        if extra:
            linhas.insert(3, extra)
        rec.eventos.append(Evento(t, "syscall", linhas, tl=not pos, pid=task.pcb.pid))
        if pos:
            rec.motivo = ("syscall", sc, ate)

    def _io_real(self, task, sc, t):
        """read_disk vira uma requisição real na camada de E/S (Etapa 2): escalonamento do braço etc."""
        if sc.nome != "read_disk" or self.es is None:
            return None
        blocos = self.es.blocos_gravados()
        if not blocos:
            return "- E/S real: o disco ainda não tem arquivos gravados; bloqueio apenas simulado."
        bloco = random.Random(f"{self.semente}:io:{t}:{task.rotulo}").choice(blocos)
        self.es.origem = "Gerenciador de Processos (syscall read_disk)"
        self.disco_usado = True
        self.es.read_block(bloco)
        return f"- E/S real: leitura do bloco {bloco} enviada à camada de E/S (Etapa 2)."

    def _concluir_es(self, ev, rec, t):
        task, sc = ev["task"], ev["sc"]
        if task.estado != BLOQUEADO:
            return
        task.bloq = None
        self._set(task, PRONTO, t, f"fim de {sc.nome}")
        rec.eventos.append(Evento(t, "io_fim", [
            f"Evento E/S: {task.rotulo} encerra {sc.descricao[0]} -> Estado BLOQUEADO -> PRONTO"], pid=task.pcb.pid))

    # ------------------------------------------------------------ gatilhos por tempo de CPU
    def _gatilhos(self, task, rec, t, pos):
        """Dispara o que depende do tempo de CPU já consumido. True se a thread bloqueou."""
        while True:
            mudou = False
            for op in task.mops:
                if op.fase == "segurando" and task.cpu >= op.libera_em:
                    self._soltar(self._mutex(op.mutex), task, op, t, rec)
                    mudou = True
            for op in task.mops:
                if op.fase == "pendente" and task.cpu >= op.at:
                    if not self._tentar_mutex(task, op, rec, t, pos):
                        return True
                    mudou = True
            for sc in task.syscalls:
                if not sc.feita and task.cpu >= sc.at:
                    self._syscall(task, sc, rec, t, pos)
                    return True
            if not mudou:
                return False

    # ------------------------------------------------------------ o relógio
    def _tick(self, forcar=None):
        t = self.t
        rec = Tick(t)
        for pcb in sorted(self.pcbs.values(), key=lambda p: p.pid):
            if pcb.estado == NOVO and pcb.chegada <= t:
                self._admitir(pcb, t, rec)
        for ev in sorted((e for e in self.es_pend if e["quando"] <= t), key=lambda e: (e["quando"], e["seq"])):
            self.es_pend.remove(ev)
            self._concluir_es(ev, rec, t)
        self._preemptar(forcar)
        self._despachar(rec, t, forcar)
        task = self.corrente
        if task is not None:
            rec.task = task
            self._referenciar(task, rec)
            task.cpu += 1
            task.restante -= 1
            self.fatia += 1
            self.ocupado += 1
        else:
            self.ocioso += 1
            rec.ociosa_por = ("aguardando E/S ou mutex" if any(x.estado == BLOQUEADO for x in self._tasks())
                              else "sem processos prontos")
        self._contabilizar()
        self.t = t + 1
        if task is not None:
            self._pos_tick(task, rec)
        self.recs.append(rec)
        return rec

    def _preemptar(self, forcar):
        cur = self.corrente
        if cur is None or not self.recs:
            return
        prontos = self._prontas()
        if not prontos:
            return
        motivo = None
        if forcar is not None and cur.pcb is not forcar and any(x.pcb is forcar for x in prontos):
            motivo = ("forcado", forcar)
        elif self.politica.preempta:
            melhor = min(prontos, key=self.politica.chave)
            if melhor.pcb.prioridade < cur.pcb.prioridade:
                motivo = ("preempt", melhor)
        if motivo:
            self._set(cur, PRONTO, self.t, "preemptado")
            self.corrente, self.fatia = None, 0
            self.recs[-1].motivo = motivo

    def _despachar(self, rec, t, forcar):
        while self.corrente is None:
            prontos = self._prontas()
            if not prontos:
                return
            pool = [x for x in prontos if forcar is not None and x.pcb is forcar] or prontos
            pick = min(pool, key=self.politica.chave)
            forcar = None
            self._set(pick, EXECUTANDO, t, "despachado")
            self.corrente, self.fatia = pick, 0
            if pick.primeira is None:
                pick.primeira = t
            if pick.pcb.primeira is None:
                pick.pcb.primeira = t
            if self.ultimo is not pick:
                self.trocas += 1
                pick.pcb.trocas += 1
                rec.despacho = (self.ultimo, pick)
            self.ultimo = pick
            self._gatilhos(pick, rec, t, pos=False)          # pode bloquear já na entrada (instante 0)

    def _referenciar(self, task, rec):
        mp = self.mm.procs.get(task.pcb.pid)
        if mp is None:
            return
        if mp.tipo == "critical":
            rec.mem = {"critico": True, "faixa": (mp.segmento.inicio, mp.segmento.fim)}
            return
        pagina, escrita = task.proxima_pagina(mp.paginas)
        frame, info = self.mm.referenciar(mp, pagina, escrita, agora=self.mm_base + rec.t1)
        task.pcb.refs += 1
        if not info["hit"]:
            task.pcb.faltas += 1
            self.faltas += 1
        rec.mem = {"critico": False, "pagina": pagina, "escrita": escrita, "frame": frame.idx, "info": info,
                   "pid": task.pcb.pid, "ultimo": frame.ultimo_acesso - self.mm_base,
                   "contagem": frame.contagem, "sujo": frame.sujo}

    def _contabilizar(self):
        for pcb in self.pcbs.values():
            if pcb.estado in (NOVO, CONCLUIDO):
                continue
            for task in pcb.tasks:
                if task.estado == PRONTO:
                    task.espera += 1
                elif task.estado == BLOQUEADO:
                    task.bloqueado += 1
            if pcb.estado == PRONTO:
                pcb.espera += 1
            elif pcb.estado == BLOQUEADO:
                pcb.bloqueado += 1

    def _pos_tick(self, task, rec):
        t = self.t
        if task.restante == 0:
            self._concluir_task(task, rec, t)
        elif self._gatilhos(task, rec, t, pos=True):
            return
        elif self.politica.quantum and self.fatia >= self.quantum:
            self._set(task, PRONTO, t, "quantum expirou")
            self.corrente, self.fatia = None, 0
            rec.motivo = ("quantum", task.pcb.prioridade)

    def _concluir_task(self, task, rec, t):
        for op in task.mops:
            if op.fase == "segurando":
                self._soltar(self._mutex(op.mutex), task, op, t, rec, auto=True)
        task.fim = t
        self._set(task, CONCLUIDO, t, "burst concluído")
        self.corrente, self.fatia = None, 0
        pcb = task.pcb
        pronta_no_nivel = any(x.estado == PRONTO and x.pcb.prioridade == pcb.prioridade for x in self._tasks())
        processo_fim = pcb.estado == CONCLUIDO
        if processo_fim:
            pcb.fim = t
            mp = self.mm.procs.get(pcb.pid)
            if mp is not None and pcb.tipo == "normal":
                self.mm.liberar_paginas(mp)               # memória virtual devolvida ao concluir
        rec.motivo = ("done", task, processo_fim, not pronta_no_nivel)
        rec.eventos.append(Evento(t, "fim", [
            f"PID {pcb.pid} CONCLUÍDO." if processo_fim else
            f"Thread {task.nome} (PID {pcb.pid}) CONCLUÍDA."], tl=False, pid=pcb.pid))

    # ------------------------------------------------------------ execução em lote
    def tem_trabalho(self):
        return any(p.estado != CONCLUIDO for p in self.pcbs.values())

    def deadlock(self):
        """Linhas que descrevem o deadlock (ou None): ninguém pode andar e nada vai acordar ninguém."""
        if self.corrente or self._prontas() or self.es_pend or not self.tem_trabalho():
            return None
        if any(p.estado == NOVO for p in self.pcbs.values()):
            return None
        presos = [x for x in self._tasks() if x.estado == BLOQUEADO and x.bloq and x.bloq["tipo"] == "mutex"]
        if not presos:
            return None
        linhas = ["[DEADLOCK DETECTADO]: nenhuma thread pode prosseguir (espera circular por mutex):"]
        for x in presos:
            m = self.mutexes[x.bloq["mutex"]]
            linhas.append(f"- {x.rotulo} aguarda '{m.nome}', mantido por {m.dono.rotulo if m.dono else '?'}")
        return linhas

    def executar_passos(self, n, forcar=None):
        """Roda até `n` ms. Retorna (ticks, parada) com parada em {None, 'deadlock', 'fim'}."""
        recs = []
        for i in range(n):
            if not self.tem_trabalho():
                return recs, "fim"
            if self.deadlock():
                return recs, "deadlock"
            recs.append(self._tick(forcar if i == 0 else None))
        return recs, None

    def configurar(self, politica, quantum, preempta=True):
        self.politica = politica if preempta else politica.sem_preempcao()
        self.quantum = quantum

    def executar_completo(self, politica, quantum, preempta=True):
        self.configurar(politica, quantum, preempta)
        self.reiniciar()
        return self.rodar_ate_o_fim()

    def rodar_ate_o_fim(self):
        parada = None
        while self.tem_trabalho():
            if self.deadlock():
                parada = "deadlock"
                break
            if self.t >= LIMITE_TICKS:
                parada = "limite"
                break
            self._tick()
        return self.recs, parada

    def pos_comando(self):
        """Gancho do shell: devolve à E/S a identificação de origem padrão."""
        if self.disco_usado and self.es is not None:
            self.es.origem = "Sistema de Arquivos"
            self.disco_usado = False
