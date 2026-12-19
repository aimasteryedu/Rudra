"""Generate the futuristic RUDRA-AI emblem (multi-size ICO + PNG + PWA 192/512)."""
from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter


def render_rudra_icon(size: int = 512) -> Image.Image:
    s = size
    cx = cy = s / 2
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))

    # Deep obsidian-carbon rounded squircle
    pad = int(s * 0.045)
    radius = int(s * 0.24)
    bg = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(bg).rounded_rectangle([pad, pad, s - pad, s - pad], radius=radius, fill=(4, 7, 15, 255))

    # Atmospheric inner aura (cryo cyan + subtle solar amber/gold accent for Rudra)
    glow_bg = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_bg)
    gd.ellipse([cx - s * 0.36, cy - s * 0.34, cx + s * 0.36, cy + s * 0.34], fill=(14, 165, 233, 85))
    gd.ellipse([cx - s * 0.20, cy - s * 0.22, cx + s * 0.20, cy + s * 0.16], fill=(56, 232, 255, 70))
    gd.ellipse([cx - s * 0.18, cy + s * 0.04, cx + s * 0.18, cy + s * 0.32], fill=(245, 158, 11, 55))
    glow_bg = glow_bg.filter(ImageFilter.GaussianBlur(radius=s * 0.085))

    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([pad, pad, s - pad, s - pad], radius=radius, fill=255)
    img.paste(bg, (0, 0))
    img.paste(Image.alpha_composite(img, glow_bg), (0, 0), mask)

    # Metallic dual-tone glass rim
    rim = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(rim).rounded_rectangle(
        [pad + 2, pad + 2, s - pad - 2, s - pad - 2],
        radius=radius,
        outline=(56, 232, 255, 135),
        width=max(2, int(s * 0.012)),
    )
    img = Image.alpha_composite(img, rim)

    def draw_orbit(angle_deg: float, rx: float, ry: float, color: tuple[int, int, int, int], width: int, glow_a: int = 125):
        layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        rad = math.radians(angle_deg)
        ca, sa = math.cos(rad), math.sin(rad)
        pts = []
        for i in range(181):
            t = (i / 180) * 2 * math.pi
            x0, y0 = rx * math.cos(t), ry * math.sin(t)
            pts.append((cx + x0 * ca - y0 * sa, cy + x0 * sa + y0 * ca))
        ld.line(pts, fill=color, width=width, joint="curve")
        gl = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        ImageDraw.Draw(gl).line(pts, fill=(color[0], color[1], color[2], glow_a), width=int(width * 2.4), joint="curve")
        gl = gl.filter(ImageFilter.GaussianBlur(radius=s * 0.02))
        return Image.alpha_composite(gl, layer)

    # Outer precision compass ring
    img = Image.alpha_composite(img, draw_orbit(0, s * 0.34, s * 0.34, (148, 210, 255, 70), max(2, int(s * 0.008)), 30))
    # Tilted orbital rings (cyan + solar gold + emerald)
    img = Image.alpha_composite(img, draw_orbit(32, s * 0.31, s * 0.13, (251, 191, 36, 220), max(3, int(s * 0.017)), 110))
    img = Image.alpha_composite(img, draw_orbit(-32, s * 0.31, s * 0.13, (56, 232, 255, 240), max(4, int(s * 0.022)), 140))

    # Minimal geometric "Rudra EYE" vesica piscis aperture
    eye_glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    egd = ImageDraw.Draw(eye_glow)
    eye_pts = []
    ew = s * 0.23
    eh = s * 0.125
    for i in range(60):
        t = (i / 60) * math.pi
        eye_pts.append((cx - ew + 2 * ew * (i / 59), cy - eh * math.sin(t)))
    for i in range(60):
        t = (i / 60) * math.pi
        eye_pts.append((cx + ew - 2 * ew * (i / 59), cy + eh * math.sin(t)))
    egd.polygon(eye_pts, fill=(10, 22, 38, 230), outline=(56, 232, 255, 245))
    egd.line(eye_pts + [eye_pts[0]], fill=(56, 232, 255, 240), width=max(3, int(s * 0.016)), joint="curve")
    eye_bl = eye_glow.filter(ImageFilter.GaussianBlur(radius=s * 0.018))
    img = Image.alpha_composite(img, eye_bl)
    img = Image.alpha_composite(img, eye_glow)

    # Central Rudra iris + glowing pupil + top trident spire accent
    iris = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    idraw = ImageDraw.Draw(iris)
    r1 = s * 0.095
    idraw.ellipse([cx - r1, cy - r1, cx + r1, cy + r1], fill=(14, 165, 233, 255))
    r2 = s * 0.068
    idraw.ellipse([cx - r2, cy - r2, cx + r2, cy + r2], fill=(112, 244, 255, 255))
    r3 = s * 0.036
    idraw.ellipse([cx - r3, cy - r3, cx + r3, cy + r3], fill=(255, 251, 235, 255))
    # Specular glint
    gr = s * 0.016
    idraw.ellipse([cx - s * 0.036 - gr, cy - s * 0.034 - gr, cx - s * 0.036 + gr, cy - s * 0.034 + gr], fill=(255, 255, 255, 255))

    # Apex solar-gold diamond spire (subtle Rudra trident crown node)
    dpts = [(cx, cy - s * 0.25), (cx + s * 0.022, cy - s * 0.20), (cx, cy - s * 0.165), (cx - s * 0.022, cy - s * 0.20)]
    idraw.polygon(dpts, fill=(251, 191, 36, 255))
    img = Image.alpha_composite(img, iris)

    return img


def main() -> None:
    root = Path(__file__).resolve().parent
    assets = root / "assets"
    ui_icons = root / "ui" / "icons"
    assets.mkdir(parents=True, exist_ok=True)
    ui_icons.mkdir(parents=True, exist_ok=True)

    master = render_rudra_icon(512)
    master.save(assets / "rudra-ai-512.png", format="PNG")
    master.save(ui_icons / "icon-512.png", format="PNG")
    master.resize((192, 192), Image.Resampling.LANCZOS).save(ui_icons / "icon-192.png", format="PNG")
    master.resize((256, 256), Image.Resampling.LANCZOS).save(assets / "rudra-ai.png", format="PNG")
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.save(assets / "rudra-ai.ico", format="ICO", sizes=sizes)
    print("Generated RUDRA-AI icons (.ico, 512, 256, 192)")


if __name__ == "__main__":
    main()
