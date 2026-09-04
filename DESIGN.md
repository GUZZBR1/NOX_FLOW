# Design

## Source of truth

- Status: Active for M9 (nav reduzida a 4 destinos)
- Last refreshed: 2026-09-04
- Primary product surfaces: Início, Produção (Link, Processo, Download), Histórico e
  Configurações (Preferências, Diagnóstico)
- Evidence reviewed: `README.md`, `docs/arquitetura.md`, `docs/etapa_6_relatorio.md`,
  `src/noxflow/presentation`, `src/noxflow/application`, testes GUI e de escala M3/M6

## Brand

- Personality: desktop técnico, confiável, direto e confortável para uso cotidiano.
- Trust signals: estados explícitos, linguagem clara, progresso estável e diagnóstico acionável.
- Avoid: aparência infantil, gradientes decorativos, glassmorphism, efeitos caros e excesso de cards.

## Product goals

- Goals: tornar o fluxo completo utilizável sem terminal ou conhecimento do core; manter grandes
  listas rápidas; integrar as capacidades M2–M6 em uma experiência única.
- Non-goals: biblioteca/catálogo, contas, cloud, IA, instalador e qualquer item de M8.
- Success signals: seis áreas reais, fluxo por teclado, 1024×640, escala 100–175%, 10.000 registros
  sem widgets por linha e regressão M2–M6 aprovada.

## Personas and jobs

- Primary personas: pessoa que precisa obter mídia ou legendas existentes de URLs autorizadas.
- User jobs: analisar URL, selecionar itens, configurar saídas, acompanhar fila, reencontrar uma
  operação e entender se o ambiente está operacional.
- Key contexts of use: desktop local, sessões longas, lotes de um a milhares de itens, rede lenta.

## Information architecture

- Primary navigation: sidebar compacta com Início, Produção, Histórico e Configurações.
  Produção reúne Link, Processo (antigo Resultados) e Download atrás de um rail vertical de
  ícones sempre visível; Configurações reúne Preferências e Diagnóstico em abas internas.
- Core routes/screens: uma página por item de navegação, hospedada em `QStackedWidget`;
  Produção hospeda um `QStackedWidget` interno próprio, comutado pelo rail.
- Content hierarchy: título e descrição curtos, ação primária, conteúdo, status/ajuda contextual.

## Design principles

- Clareza operacional: estado, consequência e próxima ação devem ser evidentes.
- Densidade com escala: tabelas model/view e paginação; nenhum widget complexo por registro.
- Core como fonte de verdade: apresentação consome casos de uso e nunca replica regras.
- Tradeoffs: desempenho e acessibilidade prevalecem sobre animação ou ornamentação.

## Visual language

- Color: fundo `#080B10`, superfícies `#10151D`/`#151C26`, borda `#263140`, texto `#F4F7FB`,
  texto secundário `#9EABBA`, azul elétrico `#1687FF`; estados nunca dependem apenas de cor.
- Typography: fonte do sistema, títulos semibold, corpo 13–14 px e dados densos legíveis.
- Spacing/layout rhythm: base 8 px; margens 16–24 px; linhas de tabela 32–36 px.
- Shape/radius/elevation: raio 6–8 px, borda de 1 px, elevação mínima.
- Motion: nenhuma animação obrigatória; se usada, até 150 ms e nunca em listas/progresso frequente.
- Imagery/iconography: ícones Qt simples acompanhados de texto ou nome acessível.

## Components

- Existing components to reuse: painéis assíncronos M2–M5, modelos M3/M6 e facade da fila M6.
- New/changed components: AppShell, SideNav, PageHeader, EmptyState, InlineBanner, StatusBadge,
  FilterBar responsiva, seletor de path, linhas de diagnóstico e histórico paginado.
- Variants and states: loading, empty, error, success, disabled, selected e stale-safe.
- Token/component ownership: tokens e stylesheet centralizados em `presentation/theme.py`;
  estilos locais duplicados são proibidos.

## Accessibility

- Target standard: WCAG 2.2 AA aplicada à interface desktop quando tecnicamente pertinente.
- Keyboard/focus behavior: fluxo integral por Tab/Shift+Tab, Enter e Espaço; foco inicial na URL;
  foco visível com contraste mínimo 3:1; sem traps ou roubo de foco.
- Contrast/readability: texto normal mínimo 4.5:1; estados combinam texto e cor.
- Screen-reader semantics: labels com buddies, `accessibleName` e descrições/estados explícitos.
- Reduced motion and sensory considerations: nenhuma informação apenas por movimento ou cor.

## Responsive behavior

- Supported breakpoints/devices: janela desktop mínima 1024×640, escala 100%, 125%, 150% e 175%.
- Layout adaptations: sidebar estreita; barras quebram ou usam overflow; filtros podem recolher;
  áreas longas usam scroll; ação essencial permanece acessível.
- Touch/hover differences: hover é suplementar; toda ação é acessível por foco e teclado.

## Interaction states

- Loading: mensagem curta, ação primária desabilitada e cancelamento quando seguro.
- Empty: Processo (dentro de Produção) aponta para Início; Download e Histórico explicam
  ausência de registros.
- Error: mensagem compreensível inline; detalhe técnico fica em logs/diagnóstico.
- Success: feedback não modal e próximo destino opcional.
- Disabled: controles refletem capabilities reais do domínio.
- Offline/slow network: operações externas continuam assíncronas e canceláveis.

## Content voice

- Tone: português brasileiro claro, curto e profissional.
- Terminology: “Downloads” para a fila visual, “Histórico” para operações, nunca “biblioteca”.
- Microcopy rules: dizer o impacto e a próxima ação; não mostrar traceback ou jargão desnecessário.

## Implementation constraints

- Framework/styling system: Python 3.12, PySide6 6.11 e QSS centralizado.
- Design-token constraints: um módulo de tokens; cores hard-coded em telas devem convergir para ele.
- Performance constraints: model/view, paginação e atualizações incrementais; UI thread sem I/O lento.
- Compatibility constraints: preservar arquitetura `presentation → application → ports/domain`,
  shutdown assíncrono, snapshots, tokens e fila M6.
- Test/screenshot expectations: pytest-qt para seis telas, teclado, 1024×640, escala automatizável,
  volumes 1/100/1.000/10.000 e smoke manual documentado para escala real do sistema.

## Open questions

- [ ] Validar manualmente escala real do sistema em 125%, 150% e 175% no Linux e Windows.
- [ ] Validar visualmente contraste final em monitores reais além das razões calculadas.
- [ ] Definir ícone/logotipo oficial quando houver ativo de marca; M7 usa marca textual.
