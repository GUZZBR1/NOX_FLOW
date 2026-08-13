# Roteiro único — smoke final da Porta M1 no Windows

Este roteiro permanece **pendente de execução**. Ele deve ser usado uma única vez em Windows
10/11 x64, a partir de uma cópia local do projeto em NTFS — não por caminho UNC/WSL. Para exercitar
caminhos reais, prefira um diretório cujo nome contenha espaço e acento.

Pré-requisitos: Python 3.12.13 disponível pelo uv e FFmpeg/ffprobe já instalados e visíveis no
`PATH` do processo. O roteiro não altera o `PATH`, não instala ferramentas do sistema, não usa rede
para mídia e não inicia qualquer funcionalidade da Etapa 2.

```powershell
$ErrorActionPreference = "Stop"
$env:UV_PROJECT_ENVIRONMENT = ".venv-windows-m1"

uv lock --check
uv sync --frozen --extra dev --python 3.12.13

$Scripts = Join-Path $PWD ".venv-windows-m1\Scripts"

& "$Scripts\python.exe" --version
& "$Scripts\python.exe" -c "import PySide6, sqlalchemy, alembic, yt_dlp.version; print(PySide6.__version__, sqlalchemy.__version__, alembic.__version__, yt_dlp.version.__version__)"
& "$Scripts\yt-dlp.exe" --version
ffmpeg -version
ffprobe -version

& "$Scripts\ruff.exe" check .
& "$Scripts\ruff.exe" format --check .
& "$Scripts\mypy.exe" --no-incremental
& "$Scripts\pytest.exe" -q

& "$Scripts\noxflow-diagnose.exe"
& "$Scripts\noxflow-migrate.exe"
& "$Scripts\noxflow-migrate.exe"

$Normal = Start-Process -FilePath "$Scripts\noxflow.exe" -PassThru
Start-Sleep -Seconds 1
$NormalChildren = @(Get-CimInstance Win32_Process -Filter "ParentProcessId = $($Normal.Id)" |
    Select-Object -ExpandProperty ProcessId)
Read-Host "Execute o diagnóstico, feche a janela normal e pressione Enter"
if (-not $Normal.WaitForExit(10000)) { throw "O launcher normal não encerrou no prazo." }

$Gui = Start-Process -FilePath "$Scripts\noxflow-gui.exe" -PassThru
Start-Sleep -Seconds 1
$GuiChildren = @(Get-CimInstance Win32_Process -Filter "ParentProcessId = $($Gui.Id)" |
    Select-Object -ExpandProperty ProcessId)
Read-Host "Confirme ausência de console, execute o diagnóstico, feche a janela e pressione Enter"
if (-not $Gui.WaitForExit(10000)) { throw "O launcher gráfico não encerrou no prazo." }

foreach ($ProcessId in @($Normal.Id, $Gui.Id) + $NormalChildren + $GuiChildren) {
    if (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue) {
        throw "Um processo criado pelo smoke permaneceu ativo."
    }
}
```

## Evidência a registrar

- Windows, PowerShell, Python e versões das dependências;
- diagnóstico agregado `approved`, com yt-dlp, FFmpeg e ffprobe disponíveis;
- banco disponível, revisão `0001_m1_foundation` e versão lógica 1;
- duas migrações com a mesma revisão;
- criação do log UTF-8 sem credenciais, caminhos pessoais ou URLs sensíveis;
- abertura, diagnóstico, fechamento e reabertura da janela;
- ausência de console persistente ao usar `noxflow-gui.exe`;
- ausência de processos ou threads órfãos pertencentes às duas execuções;
- zero operações de mídia, rede funcional ou recursos da Etapa 2.
