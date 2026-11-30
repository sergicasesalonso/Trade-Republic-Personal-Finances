"""Genera los iconos de la app (escritorio, web e iOS/macOS) a partir de un único diseño.

Uso: python scripts/make_icons.py
"""

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "icon"
S = 4096  # se dibuja a 4x y se reduce para suavizar bordes


def glyph(draw: ImageDraw.ImageDraw, box: tuple[float, float, float, float], color) -> None:
    """Tres barras crecientes, alineadas abajo, dentro de ``box``."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    bar_w = w * 0.22
    gap = (w - 3 * bar_w) / 2
    heights = (0.42, 0.68, 1.0)
    r = bar_w / 2
    for i, frac in enumerate(heights):
        bx = x0 + i * (bar_w + gap)
        draw.rounded_rectangle((bx, y1 - h * frac, bx + bar_w, y1), radius=r, fill=color)


def square(full_bleed: bool, bg=(0, 0, 0, 255), fg=(255, 255, 255, 255)) -> Image.Image:
    """full_bleed=True: cuadrado sin esquinas (iOS las recorta). False: icono con esquinas y margen (macOS/Windows)."""
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if full_bleed:
        d.rectangle((0, 0, S, S), fill=bg)
        inset = S * 0.27
    else:
        m = S * 0.098  # margen estándar de la plantilla de macOS (100/1024)
        d.rounded_rectangle((m, m, S - m, S - m), radius=S * 0.18, fill=bg)
        inset = S * 0.32
    glyph(d, (inset, inset, S - inset, S - inset), fg)
    return img


def save(img: Image.Image, name: str, size: int) -> None:
    img.resize((size, size), Image.LANCZOS).save(OUT / name)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ios = square(True).convert("RGB")  # iOS no admite transparencia
    save(ios, "ios-1024.png", 1024)
    mac = square(False)
    save(mac, "macos-1024.png", 1024)
    save(mac, "app-512.png", 512)
    save(mac, "app-256.png", 256)
    mac.resize((256, 256), Image.LANCZOS).save(
        OUT / "app.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    )
    # Bandeja del sistema: fondo negro redondeado para que se vea en barras claras y oscuras.
    save(square(False), "tray-64.png", 64)
    save(square(False), "favicon-64.png", 64)
    # Glifo suelto (para la barra de menús de macOS como plantilla).
    tpl = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    glyph(ImageDraw.Draw(tpl), (S * 0.1, S * 0.1, S * 0.9, S * 0.9), (0, 0, 0, 255))
    save(tpl, "menubar-template-36.png", 36)
    print(f"Iconos generados en {OUT}")


if __name__ == "__main__":
    main()
