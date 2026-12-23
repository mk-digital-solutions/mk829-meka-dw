import asyncio, io, sys
from pathlib import Path
from PIL import Image
from playwright.async_api import async_playwright

OUT = Path("/home/hugof/mk829-meka-dw/nuvem/icones")
BLUE, NAVY, CLAY, INK = "#026AEF", "#023659", "#D97757", "#1F1A17"

# Meka symbol geometry (measured on mekatronik-simbolo-01.png, scaled):
# outer arc = ring around C, clipped to the inside of a large "cut" circle on the right.
CX, CY = 226, 256
R_IN, R_OUT = 178, 246
CUT_CX, CUT_R = CX + 662, 655


def critter(x, y, u=20):
    """Original blocky clay critter, top-left at (x, y), grid unit u. 11 x 8 units (+arms)."""
    def r(cx, cy, w, h, fill=CLAY):
        return f'<rect x="{x+cx*u}" y="{y+cy*u}" width="{w*u}" height="{h*u}" fill="{fill}"/>'
    parts = [
        r(1, 0, 9, 1),          # top row (pixel rounded corners)
        r(0, 1, 11, 5),         # body
        r(-1, 2, 1, 2), r(11, 2, 1, 2),  # arms
        r(1, 6, 1, 2), r(3, 6, 1, 2), r(7, 6, 1, 2), r(9, 6, 1, 2),  # legs
        r(3, 2, 1, 2, INK), r(7, 2, 1, 2, INK),  # eyes
    ]
    return "\n    ".join(parts)


def base(motif, silhouette, title, cx=CX, cy=CY, crit=(96, 96), u=22):
    cut_cx = cx + 662
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512">
  <title>{title}</title>
  <defs>
    <clipPath id="cut"><circle cx="{cut_cx}" cy="{cy}" r="{CUT_R}"/></clipPath>
    <!-- respiro entre o motivo e o resto, para ler em tamanho pequeno -->
    <mask id="gap" maskUnits="userSpaceOnUse" x="0" y="0" width="512" height="512">
      <rect width="512" height="512" fill="#fff"/>
      <g fill="#000" stroke="#000" stroke-width="28" stroke-linejoin="round">{silhouette}</g>
    </mask>
  </defs>
  <g mask="url(#gap)">
    <!-- arco externo do simbolo Mekatronik (azul Pantone 285 C) -->
    <path clip-path="url(#cut)" fill="{BLUE}" fill-rule="evenodd"
          d="M{cx-R_OUT},{cy} a{R_OUT},{R_OUT} 0 1,0 {2*R_OUT},0 a{R_OUT},{R_OUT} 0 1,0 -{2*R_OUT},0 Z
             M{cx-R_IN},{cy} a{R_IN},{R_IN} 0 1,0 {2*R_IN},0 a{R_IN},{R_IN} 0 1,0 -{2*R_IN},0 Z"/>
    <!-- mascote: homenagem original em argila #D97757, no lugar do disco do simbolo -->
    <g>
    {critter(crit[0], crit[1], u)}
    </g>
  </g>
  {motif}
</svg>
'''


# Claude-byte: cilindro (Postgres) recebendo bytes
BYTE_SIL = """
    <path d="M84,372 v72 a110,30 0 0,0 220,0 v-72 a110,30 0 0,0 -220,0 Z"/>
    <rect x="178" y="300" width="28" height="28"/>
    <rect x="210" y="280" width="20" height="20"/>"""
BYTE = f'''<!-- Claude-byte: bytes caindo no banco -->
  <g>
    <rect x="178" y="300" width="28" height="28" fill="{CLAY}"/>
    <rect x="210" y="280" width="20" height="20" fill="{CLAY}"/>
    <path fill="{BLUE}" d="M84,372 v72 a110,30 0 0,0 220,0 v-72 Z"/>
    <ellipse cx="194" cy="372" rx="110" ry="30" fill="{BLUE}"/>
    <ellipse cx="194" cy="372" rx="84" ry="17" fill="{NAVY}"/>
    <path d="M84,410 a110,30 0 0,0 220,0 v12 a110,30 0 0,1 -220,0 Z" fill="{NAVY}"/>
  </g>'''

# Claude-Metadata: lupa sobre um grafo de lineage
META_SIL = """
    <circle cx="190" cy="372" r="92"/>
    <path d="M124,438 L66,496" stroke-width="72"/>"""
META = f'''<!-- Claude-Metadata: lupa sobre um grafo de lineage -->
  <g>
    <g stroke="{CLAY}" stroke-width="12">
      <line x1="160" y1="334" x2="160" y2="404"/>
      <line x1="160" y1="334" x2="226" y2="404"/>
    </g>
    <circle cx="160" cy="334" r="20" fill="{CLAY}"/>
    <circle cx="160" cy="404" r="20" fill="{CLAY}"/>
    <circle cx="226" cy="404" r="20" fill="{CLAY}"/>
    <circle cx="190" cy="372" r="78" fill="none" stroke="{BLUE}" stroke-width="30"/>
    <path d="M124,438 L66,496" stroke="{BLUE}" stroke-width="44" stroke-linecap="butt"/>
  </g>'''


async def render(svg_path, size):
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page(viewport={"width": size, "height": size})
        svg = svg_path.read_text()
        html = f'<html><body style="margin:0;background:transparent">{svg.replace("width=\"512\" height=\"512\"", f"width=\"{size}\" height=\"{size}\"")}</body></html>'
        await pg.set_content(html)
        png = await pg.screenshot(omit_background=True, clip={"x": 0, "y": 0, "width": size, "height": size})
        await b.close()
        return Image.open(io.BytesIO(png)).convert("RGBA")


async def main():
    for name, motif, sil, title in [("claudebyte", BYTE, BYTE_SIL, "Claude-byte"), ("claudemetadata", META, META_SIL, "Claude-Metadata")]:
        svg = OUT / f"{name}.svg"
        svg.write_text(base(motif, sil, title))
        big = await render(svg, 512)
        big.save(OUT / f"{name}-512.png")
        big2 = await render(svg, 1024)
        small = big2.resize((64, 64), Image.LANCZOS)
        small.save(OUT / f"{name}-64.png")
        if name == "claudemetadata":
            big2.resize((32, 32), Image.LANCZOS).save(OUT / "favicon-claudemetadata.ico", sizes=[(32, 32)])
        # contact sheet for review
        sheet = Image.new("RGBA", (512 + 64 + 32 + 40, 512), (255, 255, 255, 255))
        dark = Image.new("RGBA", sheet.size, (3, 7, 18, 255))
        for s in (sheet, dark):
            s.alpha_composite(big, (0, 0))
            s.alpha_composite(small, (522, 10))
            s.alpha_composite(big.resize((32, 32), Image.LANCZOS), (596, 10))
        both = Image.new("RGBA", (sheet.width, 1024))
        both.paste(sheet, (0, 0)); both.paste(dark, (0, 512))
        both.save(f"/tmp/claude-1000/s/848573459661/scratchpad/sheet-{name}.png")

asyncio.run(main())
