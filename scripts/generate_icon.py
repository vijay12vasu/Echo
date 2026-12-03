import os
from PIL import Image, ImageDraw, ImageFilter

def create_ring_icon(size):
    # Create a blank transparent image
    img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    # Calculate dimensions
    center = size / 2
    outer_radius = size * 0.4
    inner_radius = size * 0.25
    glow_radius = size * 0.45
    
    # Colors based on Echo UI (glow blue: #5f7bf4 / rgb(95, 123, 244))
    accent_color = (95, 123, 244, 255)
    glow_color = (95, 123, 244, 100)
    inner_color = (13, 10, 20, 255) # Very dark background
    
    # Draw glow
    glow_img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow_img)
    glow_width = int(size * 0.15)
    glow_box = [center - outer_radius, center - outer_radius, center + outer_radius, center + outer_radius]
    
    # Draw thick ring for glow
    for i in range(glow_width):
        alpha = int(150 * (1 - i/glow_width))
        c = (accent_color[0], accent_color[1], accent_color[2], alpha)
        r = outer_radius + (glow_width / 2) - i
        b = [center - r, center - r, center + r, center + r]
        glow_draw.ellipse(b, outline=c, width=2)
        
    # Apply blur to glow
    glow_img = glow_img.filter(ImageFilter.GaussianBlur(radius=size*0.05))
    
    # Draw main sharp ring
    main_img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    main_draw = ImageDraw.Draw(main_img)
    
    # Outer solid ring
    ring_width = max(1, int(size * 0.12))
    ring_box = [center - outer_radius, center - outer_radius, center + outer_radius, center + outer_radius]
    main_draw.ellipse(ring_box, outline=accent_color, width=ring_width)
    
    # Inner dark fill
    inner_box = [center - outer_radius + ring_width/2, center - outer_radius + ring_width/2, 
                 center + outer_radius - ring_width/2, center + outer_radius - ring_width/2]
    main_draw.ellipse(inner_box, fill=(0, 0, 0, 0)) # Leave fully transparent inside
    
    # Combine
    out = Image.alpha_composite(img, glow_img)
    out = Image.alpha_composite(out, main_img)
    
    return out

def main():
    sizes = [16, 24, 32, 48, 64, 128, 256]
    images = [create_ring_icon(size) for size in sizes]
    
    output_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "echo_icon.ico")
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    
    # Save as multi-resolution ICO
    images[0].save(
        output_path,
        format="ICO",
        sizes=[(s, s) for s in sizes],
        append_images=images[1:]
    )
    print(f"Generated multi-resolution icon at: {output_path}")

if __name__ == "__main__":
    main()
