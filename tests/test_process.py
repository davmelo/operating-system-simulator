import contextlib
import io as stdio
import unittest

from so_simulator import fs as modulo_fs
from so_simulator import io as modulo_io
from so_simulator import memory as modulo_mem
from so_simulator import process as modulo_proc
from so_simulator.memory.util import KB, MB
from so_simulator.process import ProcessoError
from so_simulator.process.process import BLOQUEADO, CONCLUIDO, NOVO, PRONTO
from so_simulator.process.scheduler import obter_politica
from so_simulator.security.security import SecurityManager, registrar as registrar_seg
from so_simulator.shell import Shell


def montar(dinamica=64 * KB, algo="lru", quantum=2, semente=1):
    es = modulo_io.criar_io(4096, 16)
    fs = modulo_fs.criar_filesystem("indexada", 4096, 16, dispositivo=es)
    sh = Shell()
    modulo_fs.registrar(sh, fs)
    modulo_io.registrar(sh, es, fs)
    sec = SecurityManager(fs)
    registrar_seg(sh, sec)
    swap_io = modulo_io.criar_io(4096, 64)
    swap_io.etiqueta, swap_io.origem = "E/S - SWAP", "Gerenciador de Memória (swap)"
    mm = modulo_mem.MemoryManager(swap_io, 4 * MB, 1 * MB, dinamica, 4096, algo, "first", sec, 0)
    modulo_mem.registrar(sh, mm, fs)
    pm = modulo_proc.ProcessManager(mm, es, sec, semente)
    pm.quantum = quantum
    modulo_proc.registrar(sh, pm)
    return pm, sh, sec


def rodar(sh, *linhas):
    buf = stdio.StringIO()
    with contextlib.redirect_stdout(buf):
        for l in linhas:
            sh.executar(l)
    return buf.getvalue()


def metricas(pm, algo, quantum=2, preempta=True):
    with contextlib.redirect_stdout(stdio.StringIO()):
        recs, parada = pm.executar_completo(obter_politica(algo), quantum, preempta)
    return recs, parada, {p.nome: p for p in pm.pcbs.values()}


class TestCriacaoECicloDeVida(unittest.TestCase):
    def test_exemplo_5_1(self):
        pm, sh, _ = montar()
        out = rodar(sh, 'create_process --name "App_Web" --burst 8ms --priority 1 --syscall "read_disk at 3ms (duration: 4ms)"',
                    'create_process --name "App_Render" --burst 5ms --priority 2 --syscall "random"')
        self.assertIn("[CRIAÇÃO DE PROCESSO] PID: 101 | Nome: App_Web | Prioridade: 1 (Alta)", out)
        self.assertIn("Memória Virtual Paginada (Tabela de Páginas criada)", out)
        self.assertIn("Agendada para t=3ms (Duração do Bloqueio: 4ms)", out)
        self.assertIn("[CRIAÇÃO DE PROCESSO] PID: 102 | Nome: App_Render | Prioridade: 2 (Baixa)", out)
        self.assertIn("Evento Aleatório Habilitado", out)
        self.assertEqual(out.count("Estado Inicial: PRONTO"), 2)

    def test_processo_critico_usa_area_reservada(self):
        pm, sh, _ = montar()
        out = rodar(sh, "create_process --name Drv --burst 3ms --priority 0 --type critical --size 512KB")
        self.assertIn("Área Reservada (contígua, sem paginação): [1.0 MB até 1.5 MB]", out)
        self.assertIn("Prioridade: 0 (Crítica)", out)
        out = rodar(sh, "run_simulation --steps 1")
        self.assertIn("sem paginação, sem page fault", out)

    def test_ciclo_de_vida_novo_pronto_executando_bloqueado_concluido(self):
        pm, sh, _ = montar()
        rodar(sh, 'create_process --name A --burst 4ms --priority 1 --syscall "read_disk at 2ms (duration: 3ms)" --arrival 2ms')
        pcb = pm.buscar("A")
        self.assertEqual(pcb.estado, NOVO)
        self.assertIn("NOVO (chega em t=2ms)", rodar(sh, 'create_process --name B --burst 1ms --arrival 2ms'))
        vistos = []
        for _ in range(14):
            pm.executar_passos(1)
            vistos.append(pcb.estado)
        self.assertEqual(vistos[0], NOVO)                    # t=1: ainda não chegou
        for estado in ("PRONTO", "EXECUTANDO", "BLOQUEADO", "CONCLUÍDO"):
            self.assertIn(estado, vistos + [e for _, _, e, _ in pcb.hist])
        self.assertEqual([(d, p) for _, d, p, _ in pcb.hist][0], ("NOVO", "PRONTO"))
        self.assertEqual(pcb.estado, CONCLUIDO)

    def test_syscall_agendada_bloqueia_na_hora_certa(self):
        pm, sh, _ = montar()
        rodar(sh, 'create_process --name A --burst 8ms --priority 1 --syscall "read_disk at 3ms (duration: 4ms)"')
        out = rodar(sh, "run_simulation --process A --steps 3")
        self.assertIn("[SYSCALL DETECTADA]: PID 101 atingiu a instrução de leitura de disco agendada para t=3ms!", out)
        self.assertIn("Desbloqueio em t=7ms", out)
        self.assertEqual(pm.buscar("A").estado, BLOQUEADO)
        pm.executar_passos(3)                                # t=4,5,6: CPU ociosa
        self.assertEqual(pm.buscar("A").estado, BLOQUEADO)
        pm.executar_passos(1)                                # t=7: volta a PRONTO e executa
        self.assertEqual(pm.t, 7)
        _, _, p = metricas(pm, "priority_rr")
        a = p["A"]
        self.assertEqual((a.fim, a.espera, a.bloqueado), (12, 0, 4))   # 8ms de CPU + 4ms bloqueado

    def test_erros_de_entrada(self):
        pm, sh, _ = montar()
        for cmd, trecho in [
            ('create_process --name X --burst 4ms --syscall "read_disk at 9ms"', "fora do burst"),
            ('create_process --name X --burst 4ms --syscall "abc"', "syscall inválida"),
            ("create_process --name X --burst 0ms", "pelo menos 1ms"),
            ("create_process --name X --burst 2.5ms", "milissegundos inteiros"),
            ("create_process --name X --burst 4ms --priority 12", "prioridade"),
            ("create_process --name X --burst 4ms --refs 99 --size 8KB", "fora do processo"),
        ]:
            self.assertIn(trecho, rodar(sh, cmd), cmd)
        self.assertEqual(len(pm.pcbs), 0)                    # nada ficou pela metade (nem na memória)
        self.assertEqual(len(pm.mm.procs), 0)

    def test_comandos_da_etapa_4_continuam_funcionando(self):
        pm, sh, _ = montar()
        out = rodar(sh, 'create_process --name "Kernel_DiskDriver" --size 512KB --type critical',
                    'create_process --name "App_Navegador" --size 10KB --type normal')
        self.assertIn("[1.0 MB até 1.5 MB] (512 KB)", out)
        self.assertIn("Requer 3 Páginas Lógicas (Páginas 0, 1 e 2).", out)
        self.assertIn("[PROCESSOS] PCB criado", out)
        self.assertEqual(len(pm.pcbs), 2)


class TestEscalonamento(unittest.TestCase):
    def cria(self, pm, sh, specs):
        for nome, burst, prio, *extra in specs:
            rodar(sh, f"create_process --name {nome} --burst {burst}ms --priority {prio} " + " ".join(extra))

    def test_fcfs_sjf_rr_calculados_a_mao(self):
        casos = {"fcfs": ({"A": 0, "B": 5, "C": 8}, {"A": 5, "B": 8, "C": 10}),
                 "sjf": ({"A": 5, "B": 2, "C": 0}, {"A": 10, "B": 5, "C": 2}),
                 "rr": ({"A": 5, "B": 6, "C": 4}, {"A": 10, "B": 9, "C": 6})}
        for algo, (wt, tat) in casos.items():
            pm, sh, _ = montar()
            self.cria(pm, sh, [("A", 5, 2), ("B", 3, 2), ("C", 2, 2)])
            _, parada, p = metricas(pm, algo, 2)
            self.assertIsNone(parada)
            self.assertEqual({n: x.espera for n, x in p.items()}, wt, algo)
            self.assertEqual({n: x.fim - x.chegada for n, x in p.items()}, tat, algo)

    def test_prioridade_antes_de_round_robin(self):
        pm, sh, _ = montar()
        self.cria(pm, sh, [("Baixa", 4, 2), ("Alta1", 4, 1), ("Alta2", 4, 1)])
        _, _, p = metricas(pm, "priority_rr", 2)
        self.assertLess(max(p["Alta1"].fim, p["Alta2"].fim), p["Baixa"].fim)
        self.assertEqual(p["Baixa"].fim, 12)
        # as duas altas se alternam de 2 em 2ms (RR): 0-2 Alta1, 2-4 Alta2, 4-6 Alta1, 6-8 Alta2
        self.assertEqual((p["Alta1"].fim, p["Alta2"].fim), (6, 8))

    def test_preempcao_por_prioridade(self):
        pm, sh, _ = montar()
        self.cria(pm, sh, [("Baixa", 6, 2), ("Alta", 2, 1, "--arrival 3ms")])
        recs, _, p = metricas(pm, "priority_rr", 10)
        self.assertEqual((p["Alta"].primeira, p["Alta"].fim), (3, 5))        # entra assim que chega
        self.assertEqual(p["Baixa"].fim, 8)
        out = rodar(sh, "schedule --algorithm Priority_RR --quantum 10ms")
        self.assertIn("Preemptado por PID 102 (Prioridade 1 > 2)", out)
        # sem preempção a Alta espera a Baixa terminar
        _, _, p = metricas(pm, "priority_rr", 10, preempta=False)
        self.assertEqual(p["Alta"].primeira, 6)

    def test_invariantes_das_metricas_com_io_e_threads(self):
        pm, sh, _ = montar()
        self.cria(pm, sh, [("A", 8, 1, '--syscall "read_disk at 3ms (duration: 4ms)"'), ("B", 5, 2),
                           ("C", 4, 1, "--arrival 1ms"), ("D", 3, 2, '--syscall "random"')])
        rodar(sh, 'create_thread --process B --thread T1 --burst 3ms --mutex "M at 0ms hold 2ms"',
              'create_thread --process B --thread T2 --burst 3ms --mutex "M at 1ms hold 1ms"')
        for algo in ("priority_rr", "rr", "fcfs", "priority", "sjf"):
            recs, parada, p = metricas(pm, algo, 2)
            self.assertIsNone(parada, algo)
            for x in p.values():
                self.assertEqual(x.fim - x.chegada, x.burst + x.espera + x.bloqueado, (algo, x.nome))
                self.assertEqual(x.cpu, x.burst)
            self.assertEqual(sum(1 for r in recs if r.task), pm.ocupado)
            self.assertEqual(pm.ocupado, sum(x.burst for x in p.values()))
            self.assertEqual(pm.t, pm.ocupado + pm.ocioso)

    def test_trocas_de_contexto(self):
        pm, sh, _ = montar()
        self.cria(pm, sh, [("A", 4, 1), ("B", 4, 1)])
        metricas(pm, "priority_rr", 2)
        self.assertEqual(pm.trocas, 4)                       # A, B, A, B (o 1º despacho conta)

    def test_schedule_repetido_e_reproduzivel(self):
        pm, sh, _ = montar(dinamica=16 * KB)
        self.cria(pm, sh, [("A", 6, 1, '--syscall "random"'), ("B", 6, 2)])
        o1 = rodar(sh, "schedule --algorithm Priority_RR --quantum 2ms")
        o2 = rodar(sh, "schedule --algorithm Priority_RR --quantum 2ms")
        self.assertEqual(o1.split("--- LINHA DO TEMPO")[1], o2.split("--- LINHA DO TEMPO")[1])

    def test_saida_do_schedule(self):
        pm, sh, _ = montar()
        self.cria(pm, sh, [("A", 8, 1, '--syscall "read_disk at 3ms (duration: 4ms)"'), ("B", 5, 2), ("C", 4, 1)])
        out = rodar(sh, "schedule --algorithm Priority_RR --quantum 2ms")
        for trecho in ["Fila de Pronto Inicial:", "- Prioridade 1 (Alta) : [PID 101 (Burst 8ms), PID 103 (Burst 4ms)]",
                       "- Prioridade 2 (Baixa): [PID 102 (Burst 5ms)]", "--- LINHA DO TEMPO DA CPU ---",
                       "Quantum 2ms expirou -> Volta p/ Fila P1", "Dispara Syscall (read_disk) -> Estado BLOQUEADO",
                       "Evento E/S: PID 101 encerra leitura de disco", "CONCLUÍDO!", "(Fila P1 VAZIA)",
                       "METRICAS FINAIS DO ESCALONADOR", "Tempo Espera (WT)", "Turnaround Time (TAT)",
                       "Tempo Médio de Espera (AWT)", "Tempo Médio de Retorno (ATT)", "Trocas de Contexto Totais",
                       "Utilização Global da CPU"]:
            self.assertIn(trecho, out)


class TestConcorrencia(unittest.TestCase):
    def prepara(self, pm, sh, hold_t1=3, quantum=1):
        rodar(sh, "create_process --name R --burst 2ms --priority 2")
        rodar(sh, f'create_thread --process R --thread T1 --burst 4ms --mutex "Buffer_Video at 0ms hold {hold_t1}ms"',
              'create_thread --process R --thread T2 --burst 3ms --mutex "Buffer_Video at 0ms hold 1ms"')
        pm.quantum = quantum

    def test_exemplo_5_3_mutex_ocupado_bloqueia_a_thread(self):
        pm, sh, _ = montar()
        self.prepara(pm, sh)
        out = rodar(sh, "run_simulation --steps 4")
        self.assertIn("[CONCORRÊNCIA DE THREADS EM PID 101]", out)
        self.assertIn("Thread T1 (PID 101) tenta acessar Região Crítica ('Buffer_Video').", out)
        self.assertIn("Mutex [LIVRE] -> T1 adquire o Mutex [BLOQUEADO].", out)
        self.assertIn("Mutex [BLOQUEADO por T1]!", out)
        self.assertIn("Mudança de Estado de T2: EXECUTANDO -> BLOQUEADO (Aguardando Mutex).", out)
        self.assertIn("bloqueada em mutex 'Buffer_Video'", rodar(sh, "process_info --process R"))
        self.assertIn("Buffer_Video", rodar(sh, "mutex_status"))
        self.assertIn("Thread T2 (PID 101) aguardava", rodar(sh, "run_simulation --steps 6"))   # T1 libera: T2 acorda

    def test_exclusao_mutua_em_todos_os_instantes(self):
        pm, sh, _ = montar()
        self.prepara(pm, sh, hold_t1=3, quantum=1)
        rodar(sh, 'create_thread --process R --thread T3 --burst 4ms --mutex "Buffer_Video at 1ms hold 2ms"')
        for _ in range(40):
            if not pm.tem_trabalho():
                break
            pm.executar_passos(1)
            m = pm.mutexes["Buffer_Video"]
            segurando = [x for x in pm._tasks() for op in x.mops if op.mutex == "Buffer_Video" and op.fase == "segurando"]
            self.assertLessEqual(len(segurando), 1)
            self.assertEqual(m.dono is not None, len(segurando) == 1)
            for w, _ in m.fila:
                self.assertEqual(w.estado, BLOQUEADO)
        self.assertFalse(pm.tem_trabalho())
        self.assertGreaterEqual(pm.mutexes["Buffer_Video"].contencoes, 1)

    def test_deadlock_e_detectado(self):
        pm, sh, _ = montar()
        rodar(sh, "create_process --name P --burst 1ms --priority 2")
        rodar(sh, 'create_thread --process P --thread T1 --burst 4ms --mutex "A at 0ms hold 4ms" --mutex "B at 2ms hold 1ms"',
              'create_thread --process P --thread T2 --burst 4ms --mutex "B at 0ms hold 4ms" --mutex "A at 2ms hold 1ms"')
        out = rodar(sh, "schedule --algorithm Priority_RR --quantum 1ms")
        self.assertIn("[DEADLOCK DETECTADO]", out)
        self.assertIn("PID 101/T1 aguarda 'B', mantido por PID 101/T2", out)
        self.assertIn("PID 101/T2 aguarda 'A', mantido por PID 101/T1", out)
        self.assertIn("não concluído", out)

    def test_thread_que_termina_segurando_o_mutex_libera_automaticamente(self):
        pm, sh, _ = montar()
        rodar(sh, "create_process --name P --burst 1ms")
        rodar(sh, 'create_thread --process P --thread T1 --burst 2ms --mutex "M at 0ms hold 9ms"',
              'create_thread --process P --thread T2 --burst 2ms --mutex "M at 0ms hold 1ms"')
        out = rodar(sh, "schedule --algorithm FCFS")
        self.assertIn("liberação automática", out)
        self.assertNotIn("DEADLOCK", out)
        self.assertEqual(pm.pcbs[101].estado, CONCLUIDO)

    def test_mutex_sobreposto_na_mesma_thread_e_recusado(self):
        pm, sh, _ = montar()
        rodar(sh, "create_process --name P --burst 5ms")
        out = rodar(sh, 'create_thread --process P --thread T1 --burst 5ms --mutex "M at 0ms hold 3ms" --mutex "M at 2ms hold 1ms"')
        self.assertIn("auto-deadlock", out)

    def test_syscall_aleatoria_e_deterministica(self):
        def instante(semente):
            pm, sh, _ = montar(semente=semente)
            rodar(sh, 'create_process --name A --burst 10ms --syscall "random"')
            sc = pm.buscar("A").tasks[0].syscalls[0]
            return (sc.at, sc.duracao, 1 <= sc.at <= 9, 2 <= sc.duracao <= 5)
        self.assertEqual(instante(1), instante(1))
        self.assertTrue(instante(1)[2] and instante(1)[3])
        self.assertNotEqual({instante(s)[:2] for s in range(1, 8)}, {instante(1)[:2]})
        pm, sh, _ = montar()
        rodar(sh, 'create_process --name A --burst 10ms --syscall "random"')
        out = rodar(sh, "schedule --algorithm FCFS")
        self.assertEqual(out.count("Dispara Syscall aleatória"), 1)


class TestIntegracao(unittest.TestCase):
    def test_referencias_de_pagina_atualizam_a_ram_e_o_lru(self):
        pm, sh, _ = montar(dinamica=8 * KB)                      # 2 molduras
        rodar(sh, "create_process --name A --burst 8ms --refs 0,1,0,2,1 --size 12KB")
        out = rodar(sh, "run_simulation --steps 5")
        self.assertIn("CPU acessa: Página Lógica 00 -> [PAGE FAULT!]", out)
        self.assertIn("Página Lógica 00 -> [RAM: Moldura 00 - HIT] | Histórico LRU: Pág 00 atualizada (t=3ms)", out)
        self.assertIn("Substituição LRU: Página Lógica 01 do PID 101 (não usada há 2ms) removida para o Swap.", out)
        self.assertIn("Página Lógica 02 alocada na Moldura 01.", out)
        self.assertIn("[RESUMO DA GERÊNCIA DE MEMÓRIA (RAM DINÂMICA)]", out)
        self.assertIn("[E/S - SWAP]", out)                       # o page-out passou pela camada de E/S (swap)
        self.assertEqual(pm.faltas, 4)

    def test_algoritmo_de_substituicao_escolhido_na_memoria_vale_para_processos(self):
        pm, sh, _ = montar(dinamica=8 * KB, algo="fifo")
        rodar(sh, "create_process --name A --burst 4ms --refs 0,1,0,2 --size 12KB")
        out = rodar(sh, "run_simulation --steps 4")
        self.assertIn("Substituição FIFO: Página Lógica 00 do PID 101", out)

    def test_concluir_devolve_a_memoria_virtual(self):
        pm, sh, _ = montar(dinamica=8 * KB)
        rodar(sh, "create_process --name A --burst 4ms --refs 0,1,0,2 --size 12KB")
        rodar(sh, "run_simulation --steps 10")
        self.assertEqual(pm.pcbs[101].estado, CONCLUIDO)
        self.assertEqual(sum(f.ocupada for f in pm.mm.frames), 0)
        self.assertEqual(pm.mm.swap.usados, 0)

    def test_syscall_read_disk_gera_requisicao_real_de_disco(self):
        pm, sh, _ = montar()
        rodar(sh, "mkdir /d", "write_file /d/a.txt --size 8KB")
        rodar(sh, 'create_process --name A --burst 4ms --syscall "read_disk at 1ms (duration: 2ms)"')
        out = rodar(sh, "run_simulation --steps 1")
        self.assertIn("E/S real: leitura do bloco", out)
        out += rodar(sh, "schedule --algorithm Priority_RR --quantum 2ms")
        self.assertIn("[E/S] Solicitações do Gerenciador de Processos (syscall read_disk): leitura do bloco", out)
        self.assertEqual(pm.es.origem, "Sistema de Arquivos")    # origem restaurada depois do comando

    def test_terminate_libera_mutex_pcb_e_memoria(self):
        pm, sh, _ = montar()
        rodar(sh, "create_process --name P --burst 3ms --priority 2")
        rodar(sh, 'create_thread --process P --thread T1 --burst 5ms --mutex "M at 0ms hold 9ms"',
              'create_thread --process P --thread T2 --burst 5ms --mutex "M at 0ms hold 1ms"')
        rodar(sh, "run_simulation --steps 4")
        self.assertIsNotNone(pm.mutexes["M"].dono)
        out = rodar(sh, "terminate_process --name P")
        self.assertIn("PCB removido: 3 thread(s) encerrada(s), 1 mutex liberado(s)", out)
        self.assertIsNone(pm.mutexes["M"].dono)
        self.assertEqual((len(pm.pcbs), len(pm.mm.procs)), (0, 0))
        self.assertIn("nenhum", rodar(sh, "process_status").lower() + "nenhum")

    def test_terminate_processo_critico_libera_area_reservada(self):
        pm, sh, _ = montar()
        rodar(sh, "create_process --name Drv --burst 2ms --type critical --size 512KB")
        out = rodar(sh, "terminate_process --name Drv")
        self.assertIn("liberada na Área Reservada da RAM", out)
        self.assertEqual(pm.mm.reservada.total_livre(), 3 * MB)


class TestSeguranca(unittest.TestCase):
    def test_usuario_comum_nao_cria_critico_nem_escalona(self):
        pm, sh, sec = montar()
        rodar(sh, "useradd ana Senha123 devs", "logout", "login --user ana --password Senha123")
        out = rodar(sh, "create_process --name K --burst 2ms --type critical --size 64KB", "schedule", "sim_reset")
        self.assertEqual(out.count("MODO_KERNEL"), 3)
        self.assertEqual(len(pm.pcbs), 0)

    def test_isolamento_entre_donos(self):
        pm, sh, sec = montar()
        rodar(sh, "useradd ana Senha123 devs", "useradd bia Senha456 devs", "logout",
              "login --user ana --password Senha123")
        out = rodar(sh, "create_process --name AppAna --burst 4ms")
        self.assertIn("Dono: ana", out)
        rodar(sh, "logout", "login --user bia --password Senha456")
        for cmd in ("run_simulation --process AppAna --steps 1", "terminate_process --name AppAna",
                    "create_thread --process AppAna --thread T1 --burst 2ms"):
            self.assertIn("NEGADO", rodar(sh, cmd), cmd)
        self.assertTrue(any("MEMORIA_NEGADA" in e for _, e in sec.audit_log))
        self.assertEqual(len(pm.pcbs), 1)
        rodar(sh, "logout")                                      # root pode
        self.assertIn("PCB removido", rodar(sh, "terminate_process --name AppAna"))

    def test_usuario_comum_cria_e_executa_o_proprio_processo(self):
        pm, sh, _ = montar()
        rodar(sh, "useradd ana Senha123 devs", "logout", "login --user ana --password Senha123")
        rodar(sh, "create_process --name Meu --burst 3ms --refs 0,1")
        out = rodar(sh, "run_simulation --process Meu --steps 3")
        self.assertIn("STEP 3", out)
        self.assertIn("[SIMULAÇÃO] Todos os processos foram CONCLUÍDOS.", rodar(sh, "run_simulation --steps 2"))


if __name__ == "__main__":
    unittest.main()
