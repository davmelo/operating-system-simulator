from ..memory.util import tamanho
from . import relatorio
from .erros import ProcessoError
from .process import parse_ms
from .scheduler import obter_politica


def _opc(args, nome, padrao=None):
    if nome in args:
        i = args.index(nome)
        if i + 1 >= len(args):
            raise ProcessoError(f"faltou o valor de {nome}")
        return args[i + 1]
    if padrao is not None:
        return padrao
    raise ProcessoError(f"faltou {nome}")


def _multi(args, nome):
    """Todas as ocorrências de uma opção repetível (--syscall, --mutex)."""
    return [args[i + 1] for i, x in enumerate(args) if x == nome and i + 1 < len(args)]


def _proc(args):
    for flag in ("--process", "--name", "--pid"):
        if flag in args:
            return _opc(args, flag)
    raise ProcessoError("faltou --process NOME (ou PID)")


def registrar(shell, pm):
    """Registra os comandos da Etapa 5. Substitui create_process/terminate_process da Etapa 4
    (que continuam funcionando: sem --burst/--priority/--syscall o comportamento é o da memória)."""
    shell.pos_comando.append(pm.pos_comando)

    def create_process(a):
        legado = not any(f in a for f in ("--burst", "--priority", "--syscall", "--refs", "--arrival"))
        pm.criar(
            _opc(a, "--name"),
            parse_ms(_opc(a, "--burst"), "burst") if "--burst" in a else None,
            int(_opc(a, "--priority")) if "--priority" in a else None,
            _opc(a, "--type", "normal"),
            _multi(a, "--syscall"),
            tamanho(_opc(a, "--size")) if "--size" in a else None,
            parse_ms(_opc(a, "--arrival"), "chegada") if "--arrival" in a else 0,
            _opc(a, "--refs") if "--refs" in a else None,
            legado)

    def terminate_process(a):
        pm.encerrar(_proc(a))

    def create_thread(a):
        pm.criar_thread(_proc(a), _opc(a, "--thread"), parse_ms(_opc(a, "--burst"), "burst"),
                        _multi(a, "--syscall"), _multi(a, "--mutex"),
                        _opc(a, "--refs") if "--refs" in a else None)

    def run_simulation(a):
        passos = int(_opc(a, "--steps", "1"))
        if passos < 1:
            raise ProcessoError("--steps deve ser >= 1")
        forcar = None
        if "--process" in a or "--pid" in a:
            pcb = pm.buscar(_proc(a))
            pm._autorizar(pcb, "executar")
            forcar = pcb
            if pcb.estado not in ("PRONTO", "EXECUTANDO"):
                print(f"[AVISO] PID {pcb.pid} está {pcb.estado}: o escalonador decide quem executa.")
                forcar = None
        recs, parada = pm.executar_passos(passos, forcar)
        print("\n".join(relatorio.passos(recs, pm)))
        print("\n".join(relatorio.tabela_ram(recs, pm)))
        if parada == "deadlock":
            print("\n" + "\n".join(pm.deadlock()))
        elif parada == "fim":
            print("\n[SIMULAÇÃO] Todos os processos foram CONCLUÍDOS.")
        elif recs and not any(r.task for r in recs):
            print("\n[SIMULAÇÃO] CPU ociosa: nenhum processo pronto.")

    def schedule(a):
        pm.exigir_root()
        pol = obter_politica(_opc(a, "--algorithm", pm.politica.nome))
        quantum = parse_ms(_opc(a, "--quantum", str(pm.quantum)), "quantum")
        if quantum < 1:
            raise ProcessoError("o quantum deve ser de pelo menos 1ms")
        if not pm.pcbs:
            raise ProcessoError("não há processos (use create_process)")
        pm.configurar(pol, quantum, "--no-preempt" not in a)
        pm.reiniciar()
        print(f"Algoritmo: {pm.politica.nome} ({pol.descricao}) | Quantum: "
              f"{quantum}ms{'' if pol.quantum else ' (não usado)'} | Preempção por prioridade: "
              f"{'SIM' if pm.politica.preempta else 'NÃO'}")
        print("\n".join(relatorio.fila_inicial(pm)))
        recs, parada = pm.rodar_ate_o_fim()
        print("\n--- LINHA DO TEMPO DA CPU ---")
        print("\n".join(relatorio.linha_do_tempo(recs, pm)))
        if parada == "deadlock":
            print("\n" + "\n".join(pm.deadlock()))
        elif parada == "limite":
            print("\n[AVISO] Simulação interrompida pelo limite de tempo.")
        print("\n".join(relatorio.metricas(pm)))

    def process_metrics(a):
        print("\n".join(relatorio.metricas(pm)))

    def process_status(a):
        print("\n".join(relatorio.status(pm)))

    def process_info(a):
        print("\n".join(relatorio.info(pm.buscar(_proc(a)))))

    def mutex_status(a):
        print("\n".join(relatorio.mutexes(pm)))

    def sched_config(a):
        if "--algorithm" in a or "--quantum" in a or "--no-preempt" in a:
            pm.configurar(obter_politica(_opc(a, "--algorithm", pm.politica.nome)),
                          parse_ms(_opc(a, "--quantum", str(pm.quantum)), "quantum"), "--no-preempt" not in a)
        print(f"Escalonador: {pm.politica.nome} | quantum {pm.quantum}ms | preempção por prioridade: "
              f"{'SIM' if pm.politica.preempta else 'NÃO'}")

    def sim_reset(a):
        pm.exigir_root()
        pm.reiniciar()
        print("Simulação reiniciada: t=0ms, todos os processos voltaram ao início (memória fria).")

    def process_seed(a):
        if a:
            pm.semente = int(a[0])
            print(f"Semente = {pm.semente}: vale para processos/threads criados daqui em diante.")
        else:
            print(f"Semente atual: {pm.semente}")

    r = shell.registrar
    r("create_process", create_process,
      'create_process --name N [--burst 8ms] [--priority 1] [--type critical|normal] [--size 32KB] '
      '[--syscall "read_disk at 3ms (duration: 4ms)" | "random"] [--arrival Nms] [--refs 2,7,4]')
    r("terminate_process", terminate_process, "terminate_process --name N | --pid P")
    r("create_thread", create_thread,
      'create_thread --process P --thread T1 --burst 3ms [--mutex "Buffer at 0ms hold 2ms"] [--syscall ...]')
    r("run_simulation", run_simulation, "run_simulation [--process P] [--steps N]  (executa N ms, passo a passo)")
    r("schedule", schedule, "schedule --algorithm Priority_RR|RR|FCFS|Priority|SJF --quantum 2ms [--no-preempt]  (root)")
    r("process_status", process_status, "process_status  (tabela de processos e estados)")
    r("process_info", process_info, "process_info --process P  (threads, syscalls, histórico de estados)")
    r("process_metrics", process_metrics, "process_metrics  (WT, TAT, trocas de contexto...)")
    r("mutex_status", mutex_status, "mutex_status  (donos e filas de espera)")
    r("sched_config", sched_config, "sched_config [--algorithm X] [--quantum Nms] [--no-preempt]")
    r("sim_reset", sim_reset, "sim_reset  (volta a simulação ao t=0; root)")
    r("process_seed", process_seed, "process_seed [N]  (semente dos eventos/referências aleatórios)")
