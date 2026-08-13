# Playlist e canal — Etapa 3

## URLs suportadas

- playlist pública: `youtube.com/playlist?list=...`;
- canal por ID: `youtube.com/channel/UC...`;
- canal por handle: `youtube.com/@handle`;
- rotas legadas públicas: `/c/nome` e `/user/nome`.

Hosts semelhantes, credenciais embutidas, portas incomuns, busca, outros sites e caminhos não
suportados são rejeitados. URL de vídeo individual deve ser usada na aba **Vídeo**.

## Análise progressiva e cancelamento

O yt-dlp é executado sem shell, cookies, login, plugins, cache, componentes remotos ou download. A
saída rasa chega linha a linha, é convertida em modelos limitados e entregue à interface em lotes de
até 64 itens ou 16 ms. Itens com ID válido mas indisponíveis podem aparecer com título seguro e
disponibilidade conhecida; entradas sem identidade estável são ignoradas.

Ao cancelar, o grupo de processos é encerrado, itens já recebidos permanecem na tabela e a origem é
marcada como parcial. Uma nova análise começa limpa; tokens de geração descartam callbacks antigos.

## Filtros e seleção

Os filtros por título Unicode/case-insensitive, intervalo de data, duração, disponibilidade e estado
local são combinados com AND. Data ou duração ausente não passa quando o filtro correspondente está
ativo; nenhum valor é inventado.

- **Selecionar tudo visível** afeta apenas o resultado filtrado;
- **Selecionar toda a origem** afeta todos os itens conhecidos e pede confirmação acima de 50;
- **Desmarcar visíveis** preserva seleções ocultas;
- **Desmarcar tudo** limpa a seleção global.

Os contadores mostram analisados, visíveis, selecionados visíveis e selecionados totais. Seleções
são identificadas por `video_id`, não pela linha.

## Escala, cache e limites

A tabela usa model/view virtualizado e não cria cards/widgets por item. O cenário local de 10.000
itens cobre carga, filtro, leitura, seleção individual/visível/origem e limpeza. O índice de linhas,
o conjunto de seleção e a deduplicação são limitados ao número de itens da sessão; JSON bruto,
thumbnails e workers concluídos não são retidos.

Não há paginação de rede nem total conhecido garantido: `--flat-playlist` produz resultados à medida
que o yt-dlp os descobre. A barra de progresso é indeterminada quando a origem não informa total.
Conteúdo privado, autenticado, removido sem ID ou bloqueado não é contornado. A M3 não baixa mídia,
legendas ou transcrições e não implementa fila.
