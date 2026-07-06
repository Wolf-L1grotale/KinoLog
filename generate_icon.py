from PIL import Image, ImageDraw, ImageFont
import os

def create_kinolog_icon(output_path="kino.ico"):
    sizes = [16, 32, 48, 64, 128, 256]
    images = []
    
    for size in sizes:
        img = _draw_icon(size)
        images.append(img)
    
    images[0].save(output_path, format="ICO", 
                  sizes=[(s, s) for s in sizes], 
                  append_images=images[1:])
    
    print(f"ICO icon saved: {output_path}")


def create_android_icons(output_dir="android/app/src/main/res"):
    densities = {
        "mipmap-mdpi": 48,
        "mipmap-hdpi": 72,
        "mipmap-xhdpi": 96,
        "mipmap-xxhdpi": 144,
        "mipmap-xxxhdpi": 192,
    }
    
    for folder, size in densities.items():
        dir_path = os.path.join(output_dir, folder)
        os.makedirs(dir_path, exist_ok=True)
        
        img = _draw_icon(size)
        
        png_path = os.path.join(dir_path, "ic_launcher.png")
        img.save(png_path, format="PNG")
        print(f"Android icon saved: {png_path}")


def _draw_icon(size):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    margin = max(2, size // 20)
    radius = max(8, size // 7)
    draw.rounded_rectangle(
        [margin, margin, size - margin, size - margin],
        radius=radius,
        fill=(18, 18, 24, 255)
    )
    
    curtain_w = max(4, size // 6)
    draw.rectangle([margin, margin, margin + curtain_w, size - margin], fill=(185, 25, 35, 255))
    draw.rectangle([size - margin - curtain_w, margin, size - margin, size - margin], fill=(185, 25, 35, 255))
    
    reel_x = size // 3
    reel_r = max(8, size // 4 - 4)
    
    draw.ellipse([reel_x - reel_r, size//2 - reel_r, 
                 reel_x + reel_r, size//2 + reel_r],
                 fill="#E8B923", outline="#2A2A2A", width=max(2, size//25))
    
    inner_offset = max(6, reel_r // 3)
    if reel_r * 2 > inner_offset * 2 + 4:
        draw.ellipse([reel_x - reel_r + inner_offset, size//2 - reel_r + inner_offset,
                     reel_x + reel_r - inner_offset, size//2 + reel_r - inner_offset],
                     fill="#1C1C22")
    
    hole_r = max(2, reel_r // 5)
    holes = [(-0.65, -0.55), (0.65, -0.55), (-0.65, 0.55), (0.65, 0.55)]
    for dx, dy in holes:
        hx = reel_x + int(reel_r * dx)
        hy = size//2 + int(reel_r * dy)
        draw.ellipse([hx - hole_r, hy - hole_r, hx + hole_r, hy + hole_r], fill="#1C1C22")
    
    book_x = size // 2 + max(6, size // 15)
    book_y = size // 3 - max(2, size // 20)
    book_w = size - book_x - max(8, size//12)
    book_h = size - book_y - max(12, size//8)
    
    if book_w > 10 and book_h > 10:
        draw.rectangle([book_x, book_y, book_x + book_w, book_y + book_h], fill="#FAF8F2")
        draw.rectangle([book_x, book_y, book_x + book_w//2 + 6, book_y + book_h], fill="#F0EDE6")
        
        line_spacing = max(4, book_h // 7)
        line_y = book_y + max(10, book_h // 5)
        for _ in range(5):
            if line_y < book_y + book_h - 8:
                draw.line([book_x + 10, line_y, book_x + book_w - 10, line_y],
                         fill="#555555", width=max(1, size//45))
                line_y += line_spacing
    
    clap_w = max(18, min(size // 3, book_w))
    clap_h = max(12, size // 6)
    clap_x = size // 2 - clap_w // 3 + max(2, size//25)
    clap_y = size // 2 - clap_h // 2 - max(4, size//25)
    
    if clap_w > 10 and clap_h > 8:
        draw.rectangle([clap_x, clap_y, clap_x + clap_w, clap_y + clap_h],
                      fill="#F5F5F5", outline="#222222", width=max(2, size//30))
        
        draw.rectangle([clap_x + 3, clap_y + 3, clap_x + clap_w - 3, clap_y + clap_h//2],
                      fill="#1F1F1F")
    
    font_size = max(12, size // 3)
    try:
        font = ImageFont.truetype("arialbd.ttf", font_size)
    except OSError:
        try:
            font = ImageFont.truetype("Arial Bold.ttf", font_size)
        except OSError:
            font = ImageFont.load_default()
    
    text = "KL"
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    
    x = (size - tw) // 2
    y = size - th - max(6, size // 10)
    
    draw.text((x, y), text, fill="#FFCC00", font=font, 
              stroke_width=max(1, size//25), stroke_fill="#000000")
    
    return img


if __name__ == "__main__":
    script_dir = os.path.dirname(os.path.abspath(__file__))
    ico_path = os.path.join(script_dir, "kino.ico")
    create_kinolog_icon(ico_path)
    
    res_dir = os.path.join(script_dir, "android", "app", "src", "main", "res")
    create_android_icons(res_dir)