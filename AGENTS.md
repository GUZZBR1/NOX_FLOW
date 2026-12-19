# Instruções para agentes neste repositório

## Pedidos de música ou playlist do YouTube

Quando o usuário mandar um link de vídeo ou de playlist e pedir para baixar, rode:

```bash
scripts/baixar.sh "<link>" ["<destino>"] [--limite N] [--workers N] [--bitrate N]
```

- Sem `<destino>`, baixa para `~/Music/NoxFlow` (padrão, 192 kbps).
- Com `<destino>` (ex.: `"I:\Músicas Mario"`), exporta depois, sem sobrescrever e pulando o que já
  foi exportado.
- Não apague nada no destino sem confirmação explícita do usuário.
- Antes de exportar para um pendrive, confirme a letra da unidade com o usuário.

Ver `docs/modulo_ia.md` para o módulo completo e as opções.

## Verificação

```bash
.venv/bin/ruff check . && .venv/bin/ruff format --check .
QT_QPA_PLATFORM=offscreen .venv/bin/pytest -q -p no:cacheprovider
```
