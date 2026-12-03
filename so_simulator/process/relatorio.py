"""Saídas de texto do gerenciador de processos: linha do tempo, passos, tabela de RAM e métricas."""
from ..memory.util import mb
from .process import CONCLUIDO
from .scheduler import rotulo_prioridade


def tabela(cabecalho, linhas):
    """Tabela ASCII com células centralizadas (como nos exemplos do enunciado)."""
    larg = [max(len(str(x)) for x in col) + 2 for col in zip(cabecalho, *linhas)]
    sep = "+" + "+".join("-" * w for w in larg) + "+"
    fmt = lambda cel: "|" + "|".join(f"{str(c):^{w}}" for c, w in zip(cel, larg)) + "|"
    return [sep, fmt(cabecalho), sep] + [fmt(l) for l in linhas] + [sep]


# ---------------------------------------------------------------- fila inicial / linha do tempo
def fila_inicial(pm):
    tasks = sorted(pm._tasks(), key=lambda x: (x.pcb.pid, x.nome != "main"))

    def item(x):
        chega = f", chega t={x.pcb.chegada}ms" if x.pcb.chegada > 0 else ""
        return f"{x.rotulo} (Burst {x.burst}ms{chega})"
    linhas = ["Fila de Pronto Inicial:"]
    if not pm.politica.usa_nivel:
        linhas.append(f"- Fila única ({pm.politica.nome}): [" + ", ".join(item(x) for x in tasks) + "]")
        return linhas
    niveis = sorted({x.pcb.prioridade for x in tasks})
    rotulos = {n: f"Prioridade {n} ({rotulo_prioridade(n)})" for n in niveis}
    w = max(len(r) for r in rotulos.values())
    for n in niveis:
        linhas.append(f"- {rotulos[n]:<{w}}: [" + ", ".join(item(x) for x in tasks if x.pcb.prioridade == n) + "]")
    return linhas


def _motivo(seg, pm):
    m = seg["motivo"]
    if m is None:
        return "(em execução)"
    tipo = m[0]
    if tipo == "quantum":
        return f"Quantum {pm.quantum}ms expirou -> Volta p/ Fila P{m[1]}"
    if tipo == "syscall":
        sc = m[1]
        return (f"Dispara Syscall{' aleatória' if sc.aleatoria else ''} ({sc.nome}) -> Estado BLOQUEADO "
                f"(até t={m[2]}ms)")
    if tipo == "mutex":
        return f"Mutex '{m[1]}' ocupado por {m[2].rotulo} -> Estado BLOQUEADO (Aguardando Mutex)"
    if tipo == "done":
        _, task, processo_fim, vazia = m
        txt = f"PID {task.pcb.pid} CONCLUÍDO!" if processo_fim else f"Thread {task.nome} (PID {task.pcb.pid}) CONCLUÍDA!"
        return txt + (f" (Fila P{task.pcb.prioridade} VAZIA)" if vazia else "")
    if tipo == "preempt":
        melhor = m[1]
        return (f"Preemptado por {melhor.rotulo} (Prioridade {melhor.pcb.prioridade} > "
                f"{seg['task'].pcb.prioridade}) -> Volta p/ Fila P{seg['task'].pcb.prioridade}")
    if tipo == "forcado":
        return f"Interrompido para executar o PID {m[1].pid} (run_simulation --process)"
    return ""


def _segmentos(recs):
    segs = []
    for rec in recs:
        if segs and segs[-1]["aberto"] and segs[-1]["task"] is rec.task:
            segs[-1]["fim"] = rec.t1
        else:
            segs.append({"task": rec.task, "ini": rec.t0, "fim": rec.t1, "aberto": True, "motivo": None,
                         "ociosa": rec.ociosa_por})
        if rec.motivo is not None:
            segs[-1]["motivo"], segs[-1]["aberto"] = rec.motivo, False
    return segs


def linha_do_tempo(recs, pm):
    if not recs:
        return []
    itens = []
    for rec in recs:
        for ev in rec.eventos:
            if ev.tl:
                itens.append((ev.t, 0, ev.linhas))
    for seg in _segmentos(recs):
        if seg["task"] is None:
            texto = f"CPU OCIOSA ({seg['ociosa']})"
        else:
            texto = f"Executando {seg['task'].rotulo} | {_motivo(seg, pm)}"
        itens.append((seg["ini"], 1, (seg, texto)))
    itens.sort(key=lambda i: (i[0], i[1]))
    wt = len(str(max(r.t1 for r in recs)))
    larg = len(f"[{0:>{wt}}ms - {0:>{wt}}ms]")
    saida = []
    for t, ordem, conteudo in itens:
        if ordem == 1:
            seg, texto = conteudo
            saida.append(f"[{seg['ini']:>{wt}}ms - {seg['fim']:>{wt}}ms] {texto}")
        else:
            saida.append(f"{f'[{t}ms]':<{larg}} {conteudo[0]}")
            saida += [" " * (larg + 1) + l for l in conteudo[1:]]
    return saida


# ---------------------------------------------------------------- run_simulation
def _historico(mm, mem):
    p, t = mem["pagina"], mem["ultimo"]
    nome = mm.sub.nome
    if nome == "LRU":
        return f"Histórico LRU: Pág {p:02d} atualizada (t={t}ms)"
    if nome == "FIFO":
        return f"FIFO: ordem de chegada mantida (Pág {p:02d}, t={t}ms)"
    if nome == "Segunda Chance":
        return f"Segunda Chance: bit R da Pág {p:02d} = 1 (t={t}ms)"
    if nome == "LFU":
        return f"LFU: contador da Pág {p:02d} = {mem['contagem']} (t={t}ms)"
    return f"NRU: Pág {p:02d} R=1 M={int(mem['sujo'])} (t={t}ms)"


def _linhas_memoria(mm, mem):
    if mem["critico"]:
        a, b = mem["faixa"]
        return [f"CPU acessa: Área Reservada [{mb(a)} - {mb(b)}] (processo crítico: sem paginação, "
                "sem page fault)"]
    p, f, info = mem["pagina"], mem["frame"], mem["info"]
    esc = " (escrita)" if mem["escrita"] else ""
    if info["hit"]:
        return [f"CPU acessa: Página Lógica {p:02d}{esc} -> [RAM: Moldura {f:02d} - HIT] | {_historico(mm, mem)}"]
    linhas = [f"CPU acessa: Página Lógica {p:02d}{esc} -> [PAGE FAULT!]"]
    v = info["vitima"]
    if v:
        destino = "removida para o Swap" if v[2] else "descartada (cópia limpa já está no Swap)"
        if mm.sub.nome == "LRU":
            linhas.append(f"Substituição LRU: Página Lógica {v[1]:02d} do PID {v[0]} (não usada há "
                          f"{info['ocioso_ms']}ms) {destino}.")
        else:
            linhas.append(f"Substituição {mm.sub.nome}: Página Lógica {v[1]:02d} do PID {v[0]} {destino}.")
            linhas += [f"  {l}" for l in info.get("explicacao", [])]
    else:
        linhas.append(f"Moldura {f:02d} livre: nenhuma substituição necessária.")
    if info["origem"] == "swap":
        linhas.append("Página recuperada do Swap (E/S de leitura).")
    linhas.append(f"Página Lógica {p:02d} alocada na Moldura {f:02d}.")
    return linhas


def passos(recs, pm):
    out, grupo = [], None
    for i, rec in enumerate(recs, 1):
        pre = [e for e in rec.eventos if e.t == rec.t0]
        pos = [e for e in rec.eventos if e.t != rec.t0]
        for e in pre:
            out += _evento(e, grupo)
            grupo = e.grupo or grupo
        if rec.task is None:
            out.append(f"\n--- STEP {i} (t={rec.t1}ms) | CPU OCIOSA ({rec.ociosa_por}) ---")
        else:
            out.append(f"\n--- STEP {i} (t={rec.t1}ms) | Executando {rec.task.rotulo} ---")
            if rec.mem:
                out += _linhas_memoria(pm.mm, rec.mem)
        for e in pos:
            out += _evento(e, grupo)
            grupo = e.grupo or grupo
    return out


def _evento(ev, grupo):
    if ev.tipo == "syscall":
        return ["", f"--- CONTINUAÇÃO DA EXECUÇÃO (t={ev.t}ms) ---"] + ev.linhas
    if ev.tipo.startswith("mutex"):
        out = [] if ev.grupo == grupo else ["", f"[{ev.grupo}]"]
        out.append(f"[t={ev.t}ms] {ev.linhas[0]}")
        return out + [" " * 8 + l for l in ev.linhas[1:]]
    return [f"[t={ev.t}ms] {l}" for l in ev.linhas]


def tabela_ram(recs, pm):
    ultimo = {}
    for rec in recs:
        if rec.mem and not rec.mem["critico"]:
            ultimo[rec.mem["frame"]] = rec.mem
    if not ultimo:
        return []
    linhas = []
    for f, m in ultimo.items():
        estado = "HIT" if m["info"]["hit"] else "PAGE FAULT (NEW)"
        linhas.append([f"Moldura {f:02d}", f"PID {m['pid']} / P{m['pagina']}", estado, f"t = {m['ultimo']} ms"])
    return (["", "[RESUMO DA GERÊNCIA DE MEMÓRIA (RAM DINÂMICA)]"]
            + tabela(["Moldura RAM (F)", "Processo/Pág", "Estado de Acesso", "Último Acesso (LRU)"], linhas))


# ---------------------------------------------------------------- métricas
def _med(xs):
    return sum(xs) / len(xs) if xs else 0.0


def metricas(pm):
    pcbs = sorted(pm.pcbs.values(), key=lambda p: (p.prioridade, p.pid))
    if not pcbs:
        return ["Nenhum processo."]
    feitos = [p for p in pcbs if p.estado == CONCLUIDO]
    linhas = []
    for p in pcbs:
        feito = p.estado == CONCLUIDO
        resp = f"{p.primeira - p.chegada} ms" if p.primeira is not None else "-"
        linhas.append([f"PID {p.pid}", p.prioridade, f"{p.chegada} ms", f"{p.burst} ms", f"{p.espera} ms",
                       f"{p.bloqueado} ms", f"{p.fim - p.chegada} ms" if feito else f"({p.estado})", resp,
                       p.faltas, p.trocas])
    out = ["", "================ METRICAS FINAIS DO ESCALONADOR ================"]
    out += tabela(["Processo", "Prioridade", "Tempo Chegada", "Burst", "Tempo Espera (WT)", "Bloqueado",
                   "Turnaround Time (TAT)", "Resposta", "Page Faults", "Despachos"], linhas)
    if any(len(p.tasks) > 1 for p in pcbs):
        out += ["", "Métricas por thread:"]
        out += tabela(["Thread", "Burst", "Espera (WT)", "Bloqueado", "Término"],
                      [[x.rotulo, f"{x.burst} ms", f"{x.espera} ms", f"{x.bloqueado} ms",
                        f"t={x.fim} ms" if x.fim is not None else f"({x.estado})"]
                       for p in pcbs for x in p.tasks])
    total = pm.ocupado + pm.ocioso
    out.append("")
    out.append(f"* Tempo Médio de Espera (AWT)  : {_med([p.espera for p in feitos]):.2f} ms")
    out.append(f"* Tempo Médio de Retorno (ATT) : {_med([p.fim - p.chegada for p in feitos]):.2f} ms")
    out.append(f"* Tempo Médio de Resposta      : "
               f"{_med([p.primeira - p.chegada for p in pcbs if p.primeira is not None]):.2f} ms")
    out.append(f"* Trocas de Contexto Totais    : {pm.trocas} trocas")
    out.append(f"* Utilização Global da CPU     : {100 * pm.ocupado / total if total else 0:.0f}%")
    out.append(f"* Tempo Total de Simulação     : {pm.t} ms (CPU ociosa: {pm.ocioso} ms)")
    out.append(f"* Vazão (Throughput)           : {len(feitos) / pm.t if pm.t else 0:.3f} processos/ms "
               f"({len(feitos)} de {len(pcbs)} concluídos)")
    out.append(f"* Page Faults (RAM dinâmica)   : {pm.faltas}")
    out.append(f"* Syscalls de E/S disparadas   : {pm.n_syscalls}")
    out.append(f"* Bloqueios por Mutex          : {pm.n_bloq_mutex}")
    if len(feitos) < len(pcbs):
        out.append(f"* ATENÇÃO: {len(pcbs) - len(feitos)} processo(s) não concluído(s) (médias só dos concluídos).")
    out += ["", "=" * 72]
    return out


# ---------------------------------------------------------------- status
def status(pm):
    if not pm.pcbs:
        return ["Nenhum processo."]
    linhas = [[f"PID {p.pid}", p.nome, p.tipo, f"{p.prioridade} ({rotulo_prioridade(p.prioridade)})", p.estado,
               f"{p.burst} ms", f"{p.cpu} ms", f"{p.burst - p.cpu} ms", len(p.tasks), p.faltas]
              for p in sorted(pm.pcbs.values(), key=lambda p: p.pid)]
    cab = (f"t = {pm.t} ms | Escalonador: {pm.politica.nome} (quantum {pm.quantum}ms, "
           f"preempção: {'SIM' if pm.politica.preempta else 'NÃO'}) | Em execução: "
           f"{pm.corrente.rotulo if pm.corrente else 'nenhum'} | Trocas: {pm.trocas}")
    return [cab] + tabela(["PID", "Nome", "Tipo", "Prioridade", "Estado", "Burst", "CPU", "Restante", "Threads",
                           "Page Faults"], linhas)


def _bloqueio(x):
    if x.bloq["tipo"] == "mutex":
        return f"mutex '{x.bloq['mutex']}'"
    return f"E/S até t={x.bloq['ate']}ms"


def info(pcb):
    out = [f"--- PROCESSO {pcb.nome} (PID {pcb.pid}) ---",
           f"Tipo: {pcb.tipo} | Dono: {pcb.dono} | Prioridade: {pcb.prioridade} ({rotulo_prioridade(pcb.prioridade)})"
           f" | Chegada: {pcb.chegada}ms | Estado: {pcb.estado}",
           f"Burst: {pcb.burst}ms | CPU consumida: {pcb.cpu}ms | Espera (WT): {pcb.espera}ms | "
           f"Bloqueado: {pcb.bloqueado}ms | Page Faults: {pcb.faltas}"]
    for x in pcb.tasks:
        out.append(f"Thread {x.nome}: {x.estado} | burst {x.burst}ms, restante {x.restante}ms"
                   + (f" | bloqueada em {_bloqueio(x)}" if x.bloq else ""))
        for sc in x.syscalls:
            out.append(f"  Syscall {sc.nome}: " + ("evento aleatório" if sc.aleatoria and not sc.feita
                                                     else f"em t={sc.at}ms (duração {sc.duracao}ms)")
                       + (" [já disparada]" if sc.feita else ""))
        for op in x.mops:
            out.append(f"  Mutex '{op.mutex}': em t={op.at}ms, retém {op.hold}ms [{op.fase}]")
    out.append("Histórico de estados:")
    out += ([f"  t={t}ms: {de} -> {para}" + (f" ({motivo})" if motivo else "")
             for t, de, para, motivo in pcb.hist] or ["  (vazio)"])
    return out


def mutexes(pm):
    if not pm.mutexes:
        return ['Nenhum mutex criado (use create_thread --mutex "Nome at 0ms hold 2ms").']
    linhas = [[m.nome, m.dono.rotulo if m.dono else "LIVRE", ", ".join(x.rotulo for x, _ in m.fila) or "-",
               m.aquisicoes, m.contencoes] for m in pm.mutexes.values()]
    return tabela(["Mutex", "Dono", "Fila de espera", "Aquisições", "Contenções"], linhas)
