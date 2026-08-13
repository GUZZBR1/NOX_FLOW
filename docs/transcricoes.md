# Transcrições existentes do YouTube

A Etapa 4 gera arquivos de texto a partir de legendas que já existem no YouTube. O NoxFlow não
usa inteligência artificial, reconhecimento de fala, tradução, áudio ou vídeo para criar uma
transcrição. Se o vídeo não oferecer uma faixa adequada, nenhum arquivo é gerado.

## Vídeo individual

1. Analise o vídeo na aba **Vídeo**.
2. Abra a aba **Transcrições** e selecione **Buscar legendas**.
3. Confira o idioma e o tipo de cada faixa.
4. Escolha o formato final.
5. Selecione **Gerar transcrição**.

A descoberta é feita sob demanda. A listagem inicial de playlist ou canal não consulta as faixas
de cada item, preservando o fluxo progressivo e a escala da Etapa 3.

## Legenda manual e automática

As duas categorias permanecem separadas:

- **Manual**: faixa publicada como legenda manual;
- **Automática**: faixa automática disponibilizada pelo YouTube.

Quando as duas existem no mesmo idioma, a faixa manual é a preferência inicial. A automática
continua visível e pode ser escolhida explicitamente. A identidade da escolha usa vídeo, código de
idioma e tipo de faixa; ela não depende da posição na lista. A faixa `live_chat` é ignorada.

Antes de obter a fonte, o NoxFlow descobre novamente as faixas do vídeo e exige a mesma identidade.
Se a faixa escolhida desapareceu, a operação falha sem trocar idioma ou tipo silenciosamente.

## Idiomas e preferência por português

A preferência inicial é determinística:

1. `pt-BR`;
2. `pt-PT`;
3. `pt`.

Dentro da mesma variante, a faixa manual vem antes da automática. Códigos diferentes não são
fundidos: a interface mostra o nome, o código real e o tipo, por exemplo
`Português (Brasil) (pt-BR) — manual`.

Se nenhuma dessas variantes portuguesas existir, o NoxFlow não pré-seleciona inglês, espanhol ou
outro idioma. Escolha uma das faixas exibidas. Não existe fallback automático entre idiomas.

## Processamento dos itens selecionados

Na aba **Transcrições**, **Gerar para selecionados** processa sequencialmente os vídeos selecionados
na aba **Playlist/Canal**. O campo **Idioma do lote** aceita um código explícito, como `pt-BR` ou
`en`. Vazio significa “preferir português”; se português não existir, o item falha isoladamente e
os demais continuam.

A política de tipo do lote é explícita:

- preferir manual e aceitar automática no mesmo idioma;
- somente manual;
- preferir automática e aceitar manual no mesmo idioma;
- somente automática.

Essa execução é a orquestração limitada da M4. Ela não implementa fila persistente, concorrência
configurável, pausa global, retry automático ou recuperação após reinício.

## Formatos de saída

| Formato | Extensão | Conteúdo |
| --- | --- | --- |
| Texto | `.txt` | Somente o texto normalizado, sem sequência ou timestamps. |
| Markdown | `.md` | Título, canal, URL, ID, idioma, tipo, fonte e o texto da transcrição. |
| SubRip | `.srt` | Cues numerados e timestamps com milissegundos. |
| WebVTT | `.vtt` | Cabeçalho `WEBVTT`, cues e timestamps WebVTT. |
| JSON | `.json` | Documento determinístico `transcript_v1`, com tempo em milissegundos. |

O JSON contém `schema_version`, `time_unit`, `video`, `source`, `language`, `track_type` e
`segments`. Cada segmento possui `sequence`, `start`, `end` e `text`.

Todos os formatos usam UTF-8 sem BOM. O conteúdo Unicode é preservado, incluindo acentos, emoji,
escritas não latinas e caracteres combinantes. SRT, VTT e JSON preservam os tempos; sobreposições
legítimas não são removidas. Fonte temporalmente inconsistente é rejeitada em vez de ser corrigida
silenciosamente.

## Origem e limites

O adaptador aceita fontes SRT e VTT já disponíveis. A descoberta limita os metadados externos a
8 MiB; a legenda-fonte é recusada acima de 16 MiB. A fonte é materializada em diretório temporário
controlado, lida como UTF-8 e removida ao sair da operação.

O yt-dlp é executado com configuração do usuário, plugins, cache, runtimes JavaScript e componentes
remotos desabilitados. O comando usa `--skip-download` e `--no-playlist`; não baixa vídeo nem áudio
e não necessita de FFmpeg para converter a transcrição.

## Destino, nomes e publicação

Os arquivos ficam no diretório de resultados da aplicação, resolvido por `QStandardPaths`:

```text
Transcricoes/
  pt-BR/
    Titulo [VIDEO_ID] [manual-transcript_v1].srt
```

Título, idioma, ID, tipo e versão de esquema passam por sanitização de componente de caminho. O
filesystem bloqueia caminhos absolutos, `..`, symlinks no destino e nomes reservados. Um arquivo
desconhecido já existente nunca é sobrescrito pelo fluxo normal: o NoxFlow escolhe um sufixo de
colisão, como ` (2)`.

A publicação segue esta ordem:

```text
UTF-8 em staging .partial
→ flush e fsync
→ validação do formato
→ verificação de cancelamento
→ os.replace para o destino final
→ fsync do diretório
→ registro do sucesso
```

Uma falha de validação ou um cancelamento anterior à publicação remove o temporário e não expõe um
arquivo final incompleto.

## Duplicidade e integridade

A identidade persistida combina:

```text
ID do vídeo
+ artifact_type = transcript
+ idioma
+ manual/automática
+ formato
+ schema_version = transcript_v1
```

Formatos, idiomas ou tipos diferentes não bloqueiam uns aos outros. Um registro `completed` somente
é reutilizado quando o arquivo existe, tem exatamente o tamanho registrado, é UTF-8 sem BOM e
passa pelo validador do formato. Arquivo ausente muda para `missing`; arquivo inválido muda para
`failed/invalid`; ambos podem ser gerados novamente.

## Ausência, erro e cancelamento

Sem faixa válida, a interface informa que não há legenda disponível e não cria TXT, JSON ou outro
artefato vazio. Um idioma ou tipo inexistente produz erro acionável sem fallback silencioso.

Descoberta, obtenção, conversão, escrita e lote executam fora da thread principal. **Cancelar**
interrompe a operação, encerra o subprocesso com escalonamento `SIGTERM → SIGKILL` no Linux quando
necessário e limpa temporários pertencentes à execução. Respostas de uma geração antiga são
ignoradas. Depois do encerramento do worker, **Nova operação** inicia outro fluxo.

## Limitações da Etapa 4

- somente legendas SRT/VTT existentes no YouTube;
- nenhuma IA, transcrição de áudio, tradução, resumo ou correção de texto;
- nenhuma mídia, MP3, remux ou recodificação;
- nenhuma fila persistente ou catálogo de transcrições;
- nenhum fallback automático para outro idioma;
- smoke de rede é opcional e separado da suíte normal offline.
