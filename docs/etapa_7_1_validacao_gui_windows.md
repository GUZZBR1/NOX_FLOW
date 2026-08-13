# M7.1 — validação GUI, escala física e smoke Windows

Este documento separa evidência automática de validação física. Um processo Qt offscreen confirma
geometria lógica, device-pixel ratio, existência e alcançabilidade por scroll; ele **não** aprova
sozinho um monitor real nem o backend gráfico do Windows.

## Evidência automática reproduzível

No Linux, a matriz técnica é executada por:

```bash
.venv/bin/pytest -q \
  tests/gui/test_m71_keyboard_accessibility.py \
  tests/integration/test_m71_scaled_gui_processes.py
```

Cada escala abre um processo novo com `QT_SCALE_FACTOR`, cria uma Foundation isolada em diretório
temporário, renderiza o shell completo no plugin offscreen e verifica:

- DPR 1, 1.25, 1.5 e 1.75;
- área lógica equivalente a 1024×640 físico;
- seis destinos e seus controles essenciais;
- ações alcançáveis por scroll, incluindo as tabs de Resultados;
- tamanho do diálogo de diagnóstico;
- fechamento limpo da janela e da Foundation.

O probe também pode ser executado isoladamente e produz uma única linha JSON:

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python tests/manual/m71_gui_probe.py \
  --scale 1.75 --physical-width 1024 --physical-height 640
```

## Checklist físico mínimo — Linux ou Windows

Em um monitor configurado para cada escala, ajuste a resolução para 1024×640 e registre apenas
`PASS` ou `FAIL`:

| Escala | Sidebar e 6 páginas | Ações essenciais via scroll | Diálogos dentro da tela | Foco visível | Resultado |
| --- | --- | --- | --- | --- | --- |
| 100% |  |  |  |  |  |
| 125% |  |  |  |  |  |
| 150% |  |  |  |  |  |
| 175% |  |  |  |  |  |

Fluxo único de teclado:

- [ ] `Ctrl+L`, URL e `Enter` abrem Resultados sem mouse.
- [ ] Tabs/setas chegam à lista, seleção simples/múltipla e opções de vídeo/MP3/legenda.
- [ ] Adicionar à fila e abrir Downloads funcionam sem mouse.
- [ ] Jobs permitem navegar e, quando aplicável, pausar, retomar e cancelar sem mouse.
- [ ] Histórico, Configurações e Diagnóstico são operáveis sem mouse.
- [ ] `Esc` fecha diálogos e nenhum controle prende o foco.

Qualquer `FAIL` mantém o critério como `FAIL`; campo vazio mantém `NÃO VALIDADO`.

## Smoke Windows

Pré-requisitos: Windows 10/11 x64, PowerShell, uv, Python 3.12.13 e FFmpeg/ffprobe no `PATH`.
Execute a partir de uma cópia NTFS local, não UNC/WSL:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\m71_smoke_windows.ps1
```

O script usa `%TEMP%\NOX_FLOW M7.1 Vídeos`, isola `APPDATA`/`LOCALAPPDATA`, roda os gates,
executa os quatro probes em processos Qt Windows, coleta transcript e JSON, registra os poucos
checks físicos inevitáveis e valida somente os PIDs pertencentes à execução. Ele não usa
`killall`, não mata por nome, não cria `.exe`/instalador e não inicia a M8.

Antes do pytest, o script resolve `ffmpeg.exe` e `ffprobe.exe` do `PATH` e os informa à fixture
controlada por `NOXFLOW_TEST_FFMPEG` e `NOXFLOW_TEST_FFPROBE`; assim os 15 casos M5 executam no
Windows em vez de serem silenciosamente ignorados.

Artefatos esperados:

- `m71-windows-evidence/m71-windows-smoke.log`;
- `m71-windows-evidence/m71-windows-results.json`.

Somente um JSON preenchido integralmente com `PASS`, junto do log sem traceback/processo órfão,
prova o smoke Windows. A ausência de ambiente Windows deve ser registrada como `NÃO VALIDADO`.
