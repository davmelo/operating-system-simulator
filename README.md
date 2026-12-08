# Simulador de Sistema Operacional Modular

Projeto de Sistemas Operacionais em Python, dividido em 5 etapas:

1. **Sistema de Arquivos** (`fs/`)
2. **Entrada/Saída e Armazenamento** (`io/`: braço de disco, RAID, SSD)
3. Segurança e Proteção (usuários, ACL, criptografia, anti-vírus)
4. **Gerenciamento de Memória** (`memory/`: área reservada contígua, paginação, swap)
5. **Gerenciamento de Processos e Concorrência** (`process/`: ciclo de vida, syscalls, mutex, escalonamento Priority+RR, métricas)

## Como rodar (Etapa 1)

```
python -m so_simulator --strategy indexada            # ou contigua
python -m so_simulator --strategy contigua --blocks 8 --block-size 4096
```

Digite `help` para ver os comandos: `mkdir`, `create`, `ls`, `tree`, `cd`, `pwd`, `cat`,
`write`, `append`, `mv`, `rm`, `rmdir`, `compact`, `fs_status [--details]`.

## Estrutura da Etapa 1

* `fs/blockdevice.py`: disco em blocos (`read_block` / `write_block`)
* `fs/allocators.py`: estratégias de alocação (contígua e indexada)
* `fs/filesystem.py`: caminhos absolutos/relativos e CRUD
* `fs/diagnostico.py`: mapa do disco e relatório de fragmentação
* `fs/comandos.py`: comandos do shell; `shell.py`: shell compartilhado entre as etapas

## Exemplo

```
> mkdir /sistema
> mkdir /sistema/notas
> create /sistema/notas/teste_simulador.txt --size 10KB
> write /sistema/notas/teste_simulador.txt --text "ola mundo"
> fs_status --details
Tamanho do Bloco de Disco: 4 KB | Total de Blocos: 16 (64 KB)

[MAPA DE ALOCAÇÃO DO DISCO (Indexada)]
Bloco 00 [INODE_RAIZ]  : Diretório '/'
Bloco 01 [INODE]       : Arquivo '/sistema/notas/teste_simulador.txt'
Bloco 02 [DADO]        : '/sistema/notas/teste_simulador.txt' (Bloco 1 - 9 bytes ocupados)
Bloco 03..15           : [LIVRE]

Mapa visual: [RiA.............]
  A = /sistema/notas/teste_simulador.txt

--- RELATÓRIO DE FRAGMENTAÇÃO ---
Arquivo 'teste_simulador.txt': real 9 bytes (9 B) | alocado 4096 bytes (1 blocos de dados + 1 de índice) | frag. interna 4087 bytes (100% de desperdício no último bloco)
Fragmentação Interna total       : 4087 bytes
Fragmentação Externa             : 0 bytes
Necessidade de Compactação       : NÃO (alocação indexada)
```

## Etapa 2: Entrada/Saída e Armazenamento

```
python -m so_simulator --io-algo sstf                          # disco único
python -m so_simulator --raid 5 --disks 3 --io-algo sstf       # RAID 5 com 3 discos
python -m so_simulator --device ssd --ssd-wl static            # SSD com Wear Leveling
python -m unittest discover -s tests -t .                      # testes
```

Camadas: `FileSystem → InputOutput → RAIDArray (discos com trilhas) | SSD (FTL)`.
O FS não mudou: `InputOutput` tem a interface do `BlockDevice`.

* `io/input_output.py`: fila de E/S; escritas são aplicadas e escalonadas no fim de cada comando
* `io/scheduler.py`: FCFS, SSTF, SCAN, C-SCAN (+ LOOK e C-LOOK); o retorno do C-SCAN conta no deslocamento
* `io/physical_disk.py`: disco com trilhas e cabeça (os blocos ficam espalhados pelas trilhas, 0..199)
* `io/raid.py`: disco único, RAID 0, 1, 4, 5 (paridade XOR, escrita completa de faixa ou read-modify-write, modo degradado, rebuild)
* `io/ssd.py`: FTL por páginas, escrita fora-do-lugar, TRIM, coleta de lixo, Wear Leveling dinâmico e estático
* `io/comandos.py`: comandos do shell

Comandos: `write_file`, `read_file`, `io_sched`, `io_algo`, `io_log`, `io_status`, `io_device`,
`raid_mode`, `raid_status`, `raid_fail`, `raid_rebuild`, `raid_check`, `raid_test`, `ssd_status`, `ssd_demo`.

### Exemplo 2.1: escalonamento SSTF

```
> io_sched --tracks 98,183,37,122,14 --head 53 --algo sstf
--- ESCALONAMENTO DE DISCO: SSTF (Shortest Seek Time First) ---
Ordem de Atendimento : 53 -> 37 -> 14 -> 98 -> 122 -> 183
Deslocamento da Cabeça: |53-37| + |37-14| + |14-98| + |98-122| + |122-183|
Total de Movimento    : 16 + 23 + 84 + 24 + 61 = 208 trilhas
```

`--algo all` compara todos os algoritmos. Cada `write_file`/`read_file`/`cat` também mostra o
escalonamento das suas requisições.

### Exemplo 2.2: gravação sob RAID 5

```
> write_file /dados/planilha.csv --size 8KB --teste-falha
Arranjo Ativo: RAID 5 (3 Discos Físicos, Blocos de 4 KB)
[E/S - DISTRIBUIÇÃO EM DISCO]
Disco 1: [Bloco 02: Dados de 'planilha.csv' - Parte 1 (4 KB)]
Disco 2: [PARIDADE : XOR(Bloco 02, Bloco 03)]
Disco 3: [Bloco 03: Dados de 'planilha.csv' - Parte 2 (4 KB)]
[TESTE DE FALHA SIMULADO]
* Falha forçada no Disco 3!
* Recuperando Bloco 03 via operação XOR: (Disco 1 XOR Disco 2) -> Reconstrução [OK]
```

(Os blocos 02 e 03 são os de dados do arquivo no FS; a paridade cai no Disco 2 porque
a faixa é a 1 e a paridade do RAID 5 gira entre os discos.)

### SSD

`io_device ssd` troca o armazenamento mantendo os dados. `ssd_status` mostra páginas
(V/I/L) e apagamentos por bloco; `ssd_demo` compara sem Wear Leveling, dinâmico e dinâmico+estático.

### Simplificações

Leituras são atendidas na hora e escritas no fim do comando; o escalonador reordena só o
atendimento físico (os dados seguem a ordem do programa). Liberar bloco (`rm`) não gera E/S no
HDD/RAID (só metadado) e vira TRIM no SSD. Blocos nunca gravados leem zeros sem E/S.

## Etapa 3: Segurança e Proteção

O módulo `security/` integra autenticação, privilégios, permissões Unix, criptografia
simulada em repouso e auditoria de integridade ao FS e à camada de E/S.

Comandos (a sessão inicial é `root`, senha `root`):

```
login --user root --password root
useradd carlos MinhaSenha devs
logout
login --user carlos --password MinhaSenha
mkdir /home/carlos/documentos
write_file /home/carlos/documentos/segredo.txt --text "meu conteúdo"
read_file /home/carlos/documentos/segredo.txt
cat /home/carlos/documentos/segredo.txt
logout
login --user root --password root
chmod /sistema/config.sys 750
encrypt_file /home/carlos/segredo.txt --key MinhaChave123
logout
login --user carlos --password MinhaSenha
read_file /home/carlos/segredo.txt --key MinhaChave123
logout
login --user root --password root
decrypt_file /home/carlos/segredo.txt --key MinhaChave123
antivirus_scan /
security_log
```

`useradd` e `groupadd` exigem root. Ao cadastrar um usuário, o simulador cria
`/home/<usuário>` com proprietário e grupo corretos (permissão inicial `750`).
Usuários comuns podem criar arquivos e subdiretórios dentro de seu próprio diretório
pessoal, mas não diretamente em `/home` ou `/`. A travessia de cada diretório do
caminho exige permissão `x`; criar/remover entradas exige `wx` no diretório pai.
`chmod`, criptografia e operações globais de manutenção/alteração de RAID/SSD também
exigem MODO_KERNEL. O hash de senha usa
PBKDF2-HMAC-SHA256 com salt aleatório. A ACL implementa permissões POSIX rwx para
proprietário, grupo e outros, além de entradas específicas por usuário via `Node.acl`.

Arquivos criptografados **não são descriptografados automaticamente**. O comando
`read_file <arquivo> --key CHAVE` exige a chave, valida o autenticador (HMAC) e só
então apresenta o conteúdo em memória; a gravação física permanece cifrada.
`read_file` sem `--key`, ou com chave incorreta, é recusado. `write_file`, `write`
e `append` em arquivos cifrados também exigem `--key`. `decrypt_file <arquivo> --key CHAVE` remove permanentemente a criptografia e grava o texto claro no disco.
A chave não é armazenada nos metadados: são persistidos apenas salt, nonce,
verificador derivado e MAC. A varredura sem a chave verifica os hashes dos blocos,
mas informa que não conseguiu validar o MAC nem procurar assinaturas no texto claro.

**Nota didática:** a cifra em repouso é uma simulação baseada em fluxo derivado de
SHA-256 e autenticação HMAC, não uma implementação criptográfica para produção.
Use uma biblioteca auditada com AES-GCM ou ChaCha20-Poly1305 em sistemas reais.

## Etapa 4: Gerenciamento de Memória

```
python -m so_simulator                                       # RAM: 4 MB reservada + 64 KB dinâmica
python -m so_simulator --ram-dynamic 12KB --replacement lru  # só 3 molduras: page faults fáceis de ver
python -m so_simulator --swap-device ssd --replacement second_chance
python -m unittest discover -s tests -t .
```

Opções: `--ram-reserved 4MB`, `--kernel-base 1MB`, `--ram-dynamic 64KB`, `--page-size 4096`,
`--replacement fifo|lru|second_chance|lfu|nru`, `--reserved-policy first|best|worst`,
`--swap-size 256KB`, `--swap-device hdd|ssd`, `--report-every 10` (0 desliga o relatório periódico).

**Modelo híbrido:** `RAM = [ Região Reservada (contígua, sem paginação) | Região Dinâmica (paginada) ]`.
O Núcleo Base (1 MB) fica fixo no início da área reservada e nunca é movido.

* `memory/reserved.py`: alocação contígua (first/best/worst-fit), lacunas, diagnóstico de fragmentação externa e compactação
* `memory/memory.py`: processos, tabela de páginas, tradução, page fault, swap, relatórios e segurança
* `memory/replacement.py`: FIFO, LRU, Segunda Chance, LFU e NRU (cada um explica a escolha da vítima) + simulador de cadeias de referência
* `memory/swap.py`: memória secundária sobre um dispositivo da Etapa 2
* `memory/comandos.py`: comandos do shell

Comandos: `create_process`, `terminate_process`, `memory_status [--reserved] [--virtual] [--process N]`,
`memory_compact --reserved`, `translate_address`, `execute_step`, `mem_write`, `mem_read`,
`memory_algo`, `memory_policy`, `memory_report [--every N]`, `swap_log`, `page_sim`.

### Exemplo 4.1: área reservada, fragmentação externa e compactação

```
> create_process --name "Kernel_DiskDriver" --size 512KB --type critical
- Alocado de forma contígua na Área Reservada: [1.0 MB até 1.5 MB] (512 KB)
> create_process --name "Kernel_NetDriver" --size 1024KB --type critical
> create_process --name "Kernel_CryptoEngine" --size 512KB --type critical
> terminate_process --name "Kernel_NetDriver"
> memory_status --reserved        # mapa com as 2 lacunas + diagnóstico (maior bloco 1024 KB)
> memory_compact --reserved       # 'Kernel_CryptoEngine' vai de [2.5 MB a 3.0 MB] para [1.5 MB a 2.0 MB]
```

### Exemplo 4.2: memória virtual, fragmentação interna e LRU

```
> create_process --name "App_Navegador" --size 10KB --type normal      # 3 páginas, 2048 Bytes de fragmentação interna
> translate_address --process App_Navegador --page 1 [--offset 100]      # [HIT] ou page fault resolvido
> execute_step --process App_Navegador --instruction "LOAD_DATA Página 2"
[PAGE FAULT DETECTADO]: Página Lógica 2 ausente na RAM!
Memória RAM cheia. Executando Substituição de Página (Algoritmo LRU):
- Analisando histórico de acesso: Página Lógica 0 do PID 100 não é usada há 60ms (Mais antiga).
- Removendo Página Lógica 0 do PID 100 da RAM -> Salvando no Swap (Disco).
```

`execute_step` entende `LOAD/READ` (leitura) e `STORE/WRITE` (escrita, liga o bit M). `page_sim --refs 7,0,1,2,0,3,0,4,2,3,0,3,2,1,2,0,1,7,0,1 --frames 3 --algo all` compara os algoritmos
(FIFO 15, LRU 12, Ótimo 9 page faults); com `1,2,3,4,1,2,5,1,2,3,4,5` aparece a anomalia de Belady no FIFO.

### Integração com as etapas anteriores

* **E/S (Etapa 2):** o swap é um dispositivo da camada de E/S. Todo page-out/page-in gera requisições
escalonadas (`[E/S - SWAP]`); com `--swap-device ssd` aparecem FTL, TRIM e Wear Leveling.
Páginas limpas que já têm cópia no swap são descartadas sem escrita.
* **Segurança (Etapa 3):** processos críticos e `memory_compact` exigem MODO_KERNEL; um usuário comum
só acessa, traduz, executa e encerra os próprios processos (as negações vão para `security_log`).
* **Processos (Etapa 5):** `MemoryManager.criar_processo/encerrar/referenciar` são a API que o
gerenciador de processos pode chamar; hoje os comandos `create_process`/`terminate_process`/`execute_step`
vivem em `memory/`.

### Simplificações

Alocação por demanda: páginas só ganham moldura no primeiro acesso (zero-fill). Substituição global
(a vítima pode ser de outro processo). O tempo é simulado: 5 ms por referência e +20 ms por page fault.
Dados das páginas são reais (`mem_write`/`mem_read`) e sobrevivem ao swap.


## Etapa 5: Gerenciamento de Processos e Concorrência

```
python -m so_simulator --ram-dynamic 16KB --quantum 2
python -m unittest discover -s tests -t .
```
Opções novas: `--quantum 2` (ms, quantum inicial) e `--seed 1` (semente dos eventos e referências aleatórios).

**Modelo.** Um processo (PCB) tem uma ou mais threads; a thread principal ('main') recebe o burst da criação e
`create_thread` acrescenta threads (o burst do processo é a soma). A CPU é escalonada entre as threads, em passos de 1 ms.
Ciclo de vida: `NOVO -> PRONTO -> EXECUTANDO -> BLOQUEADO -> CONCLUÍDO` (o estado do processo é derivado
das threads; `process_info` mostra o histórico de transições). Um instante de syscall/mutex (`at 3ms`) é medido
em **ms de CPU já consumidos pela thread**.

- `process/process.py`: PCB, threads, mutex, syscalls e o relógio da simulação
- `process/scheduler.py`: políticas `Priority_RR` (a do enunciado), `RR`, `FCFS`, `Priority` e `SJF`
- `process/relatorio.py`: linha do tempo, passos, tabela da RAM e métricas
- `process/comandos.py`: comandos do shell

Comandos: `create_process`, `terminate_process`, `create_thread`, `run_simulation`, `schedule`, `process_status`,
`process_info`, `process_metrics`, `mutex_status`, `sched_config`, `sim_reset`, `process_seed`.

### Exemplo 5.1: criação com perfil de E/S
```
> create_process --name "App_Web" --burst 8ms --priority 1 --syscall "read_disk at 3ms (duration: 4ms)"
[CRIAÇÃO DE PROCESSO] PID: 101 | Nome: App_Web | Prioridade: 1 (Alta)
Alocação     : Memória Virtual Paginada (Tabela de Páginas criada) - 8 página(s) de 4 KB
Syscall/I/O  : Agendada para t=3ms (Duração do Bloqueio: 4ms)
Estado Inicial: PRONTO
> create_process --name "App_Render" --burst 5ms --priority 2 --syscall "random"
```
`--syscall` pode se repetir. `random` sorteia (com a semente) o instante e a duração de um evento de E/S, revelado só quando
dispara. Também existem `--type critical` (Área Reservada, sem paginação), `--size`, `--arrival Nms` e `--refs 2,7,4w`
(sequência fixa de páginas; `w` = escrita). Sem `--burst/--priority/--syscall` o comando se comporta como na Etapa 4.

### Exemplo 5.2 e 5.3: execução passo a passo, page fault, syscall e mutex
```
> run_simulation --process App_Web --steps 3
--- STEP 3 (t=3ms) | Executando PID 101 ---
CPU acessa: Página Lógica 04 -> [PAGE FAULT!]
Substituição LRU: Página Lógica 01 do PID 102 (não usada há 30ms) removida para o Swap.
Página Lógica 04 alocada na Moldura 08.
--- CONTINUAÇÃO DA EXECUÇÃO (t=3ms) ---
[SYSCALL DETECTADA]: PID 101 atingiu a instrução de leitura de disco agendada para t=3ms!
- Mudança de Estado: EXECUTANDO -> BLOQUEADO (E/S de Disco).
- Tempo de Retorno Previsto do Bloqueio: 4ms (Desbloqueio em t=7ms).
[RESUMO DA GERÊNCIA DE MEMÓRIA (RAM DINÂMICA)]   (tabela: moldura, processo/página, HIT ou PAGE FAULT, último acesso)

> create_thread --process App_Render --thread T1 --burst 4ms --mutex "Buffer_Video at 0ms hold 3ms"
> create_thread --process App_Render --thread T2 --burst 3ms --mutex "Buffer_Video at 0ms hold 1ms"
[t=4ms] Thread T1 (PID 102) tenta acessar Região Crítica ('Buffer_Video').
        Mutex [LIVRE] -> T1 adquire o Mutex [BLOQUEADO].
[t=5ms] Thread T2 (PID 102) tenta acessar Região Crítica ('Buffer_Video').
        Mutex [BLOQUEADO por T1]!
        - Mudança de Estado de T2: EXECUTANDO -> BLOQUEADO (Aguardando Mutex).
```
(Os números de moldura/tempos acima são os do enunciado; a saída real depende da RAM e das referências.)
Se as threads travarem em esperas circulares por mutex, a simulação detecta e relata o **DEADLOCK**.

### Exemplo 5.4: Priority + Round-Robin e métricas
```
> schedule --algorithm Priority_RR --quantum 2ms
Fila de Pronto Inicial:
- Prioridade 1 (Alta) : [PID 101 (Burst 8ms), PID 103 (Burst 4ms)]
- Prioridade 2 (Baixa): [PID 102 (Burst 5ms)]
--- LINHA DO TEMPO DA CPU ---
[0ms - 2ms] Executando PID 101 | Quantum 2ms expirou -> Volta p/ Fila P1
[2ms - 4ms] Executando PID 103 | Quantum 2ms expirou -> Volta p/ Fila P1
[4ms - 5ms] Executando PID 101 | Dispara Syscall (read_disk) -> Estado BLOQUEADO (até t=9ms)
...
================ METRICAS FINAIS DO ESCALONADOR ================   (tabela por processo + médias)
```
`schedule` (só root) reinicia a simulação em t=0 (memória fria) e roda todos os processos até o fim.
Filas por prioridade (menor número = mais prioritário), Round-Robin com o quantum dentro de cada fila e **preempção**
quando um processo mais prioritário fica pronto (`--no-preempt` desliga). Rodar de novo gera a mesma saída.

**Métricas.** WT = tempo na fila de PRONTO; TAT = término - chegada; também Bloqueado, Resposta e Page Faults. Vale
`TAT = burst + WT + bloqueado` (os testes conferem). Troca de contexto = a CPU passa a uma thread diferente da última que
rodou (o 1º despacho conta). Há ainda AWT, ATT, resposta média, utilização da CPU, vazão, syscalls e bloqueios por mutex.
Sem E/S a fórmula é a clássica `WT = TAT - burst`; com E/S o tempo bloqueado aparece em coluna própria.

### Integração com as etapas anteriores
- **Memória (Etapa 4):** cada ms executado referencia uma página (localidade pseudoaleatória ou `--refs`); page fault,
  substituição (o algoritmo de `memory_algo`), swap e a tabela da RAM vêm do `MemoryManager`. Processos `critical`
  usam a Área Reservada (sem page fault). Ao concluir, o processo devolve molduras e swap.
- **E/S (Etapa 2):** `read_disk` envia uma leitura real de um bloco gravado à camada de E/S (escalonamento do braço,
  RAID ou SSD); o log aparece como `Solicitações do Gerenciador de Processos`.
- **Segurança (Etapa 3):** processo crítico e `schedule`/`sim_reset` exigem MODO_KERNEL; o usuário comum só cria,
  executa e encerra os próprios processos (negações em `security_log`).

### Simplificações
Uma CPU, tempo em ms inteiros, syscall bloqueia só a thread que a chamou, page fault não bloqueia a thread,
liberação de mutex por tempo de CPU retido (ou ao terminar), fila de espera do mutex em FIFO.

## Executável na web (GitHub Pages)

O simulador roda **inteiro no navegador**: o Python é executado via [Pyodide](https://pyodide.org) (WebAssembly), sem servidor.
A página é `web/index.html` (terminal com histórico, botão **Reiniciar**, campo de **Opções** de inicialização e uma lista de
**Exemplos prontos** das 5 etapas). A ponte entre a página e o simulador é `so_simulator/web.py`.

**Publicar (uma vez):**
1. Faça o merge no `main` e dê push (o repositório precisa ser **público** no plano gratuito do GitHub).
2. No GitHub: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
3. A aba **Actions** roda o workflow *Publicar simulador na web* (roda os testes, gera `web/so_simulator.zip` e publica).
   O link fica em `https://davmelo.github.io/operating-system-simulator/` (também aparece no resumo do workflow).

**Testar localmente:** `python build_web.py && cd web && python -m http.server 8000` e abrir `http://localhost:8000`.

**Sem Actions:** `python build_web.py docs`, commit da pasta `docs/` e **Pages → Deploy from a branch → `/docs`**.

Observações: o 1º acesso baixa ~10 MB do Pyodide (depois fica em cache); no navegador a senha do `login` deve ir na linha
(`login --user ana --password SENHA`) e o PBKDF2 usa menos iterações (Python puro). O estado vive só na aba (recarregar
reinicia o simulador).
