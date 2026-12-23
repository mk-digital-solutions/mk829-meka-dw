# Ícones do Claude-byte e do Claude-Metadata

Dois ícones irmãos para as ferramentas internas que substituem o Airbyte e o OpenMetadata no Meka DW
na nuvem:

| arquivo | ferramenta | o que faz |
|---|---|---|
| `claudebyte.svg`, `claudebyte-512.png`, `claudebyte-64.png` | Claude-byte | ingestão: Google Sheets, MySQL e OData para o Postgres |
| `claudemetadata.svg`, `claudemetadata-512.png`, `claudemetadata-64.png`, `favicon-claudemetadata.ico` (32 px) | Claude-Metadata | catálogo: descrição de tabela e coluna, lineage, página estática |

## O conceito

O símbolo da Mekatronik é um disco com um arco externo que o abraça pela direita. Nos dois ícones o
**arco fica**, com a mesma proporção e o mesmo corte curvo do símbolo oficial (medidos no
`mekatronik-simbolo-01.png`), e o **disco dá lugar a um bichinho de pixel cor de argila**, uma homenagem
ao mascote do Claude desenhada do zero (não é cópia nem traço de arquivo da Anthropic, nem usa o
logotipo dela). O arco azul e o bichinho laranja são o que faz dos dois um par.

O motivo de baixo é o que distingue um do outro:

- **Claude-byte:** dois bytes (quadradinhos da cor do bichinho) caem dele para dentro de um cilindro, o
  banco. Ele busca os dados e entrega no Postgres.
- **Claude-Metadata:** uma lupa sobre um grafinho de três nós ligados, o lineage. Ele olha o que há no
  banco e diz de onde cada coisa veio.

Um respiro transparente separa o motivo do resto, para o desenho continuar legível a 32 px. Fundo
transparente, desenho chapado, sem gradiente e sem texto, como pede a marca.

## Paleta

| cor | HEX | origem | onde |
|---|---|---|---|
| Azul Mekatronik (Pantone 285 C) | `#026AEF` | manual da marca, cor principal | arco, cilindro, lupa |
| Navy Mekatronik (Pantone 302 C) | `#023659` | manual da marca, par do azul | topo e faixa do cilindro (só como detalhe sobre o azul, porque some em fundo escuro) |
| Argila | `#D97757` | homenagem ao Claude, fora da paleta da marca | bichinho, bytes, nós do lineage |
| Tinta | `#1F1A17` | neutro | olhos do bichinho |

A argila fica perto do laranja acentual da marca (`#EF8E5E`, Pantone 1635 C) e, como manda a regra
das cores acentuais, aparece sempre ao lado do azul.

## Como regerar

Os PNG e o `.ico` saem do SVG renderizado no Chromium do Playwright (fundo transparente), a 512 px
direto e a 1024 px reduzido com Lanczos para 64 e 32 px. Não há `rsvg-convert`, Inkscape nem
ImageMagick nesta máquina; qualquer um deles serve, se instalado.
