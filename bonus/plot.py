#!/usr/bin/env python3
"""Generate a simple before/after bar chart as BMP, then convert to PNG with sips."""

import struct
import subprocess
from pathlib import Path

# Data
categories = ["Correct", "Unsupported"]
baseline = [10, 3]
solution = [12, 1]

# Image dimensions
width = 500
height = 350
margin = 60
chart_width = width - 2 * margin
chart_height = height - 2 * margin

max_val = max(max(baseline), max(solution))
bar_group_width = chart_width / len(categories)
bar_width = bar_group_width * 0.35
gap = bar_group_width * 0.15

# Create BMP pixel data (RGB, bottom-up)
def create_bmp():
    # Initialize white background
    pixels = [[(255, 255, 255) for _ in range(width)] for _ in range(height)]

    # Draw axes
    axis_color = (0, 0, 0)
    # Y axis
    for y in range(margin, height - margin):
        pixels[y][margin] = axis_color
    # X axis
    for x in range(margin, width - margin):
        pixels[height - margin][x] = axis_color

    # Draw bars
    colors = [(66, 133, 244), (219, 68, 55)]  # blue for baseline, red for solution
    for i, cat in enumerate(categories):
        x_center = margin + (i + 0.5) * bar_group_width
        # Baseline bar (left)
        x0 = int(x_center - bar_width - gap/2)
        x1 = int(x_center - gap/2)
        h = int(baseline[i] / max_val * chart_height)
        y_top = height - margin - h
        for x in range(x0, x1):
            for y in range(y_top, height - margin):
                if 0 <= y < height and 0 <= x < width:
                    pixels[y][x] = colors[0]
        # Solution bar (right)
        x0 = int(x_center + gap/2)
        x1 = int(x_center + bar_width + gap/2)
        h = int(solution[i] / max_val * chart_height)
        y_top = height - margin - h
        for x in range(x0, x1):
            for y in range(y_top, height - margin):
                if 0 <= y < height and 0 <= x < width:
                    pixels[y][x] = colors[1]

    # Draw labels (simple text not supported in pure BMP, we'll skip text)
    # We'll just add a legend at top right
    legend_y = margin
    for idx, (label, color) in enumerate(zip(["Baseline", "Solution"], colors)):
        lx = width - margin - 120
        ly = legend_y + idx * 20
        # Draw small rectangle
        for x in range(lx, lx + 15):
            for y in range(ly, ly + 10):
                if 0 <= y < height and 0 <= x < width:
                    pixels[y][x] = color

    # Convert to bytes (BMP format)
    # BMP header
    file_header = struct.pack('<2sIHHI', b'BM', 54 + width * height * 3, 0, 0, 54)
    info_header = struct.pack('<IiiHHIIiiII',
        40, width, height, 1, 24, 0, width * height * 3, 0, 0, 0, 0)
    row_padding = (4 - (width * 3) % 4) % 4
    pixel_data = bytearray()
    for y in range(height - 1, -1, -1):  # bottom-up
        row = bytearray()
        for x in range(width):
            r, g, b = pixels[y][x]
            row.extend([b, g, r])  # BMP stores BGR
        row.extend([0] * row_padding)
        pixel_data.extend(row)
    return file_header + info_header + pixel_data

bmp_path = Path("results/before_after.bmp")
png_path = Path("results/before_after.png")
bmp_path.parent.mkdir(exist_ok=True)
bmp_path.write_bytes(create_bmp())
print(f"BMP written to {bmp_path}")

# Convert with sips
try:
    subprocess.run(["sips", "-s", "format", "png", str(bmp_path), "--out", str(png_path)], check=True)
    print(f"PNG written to {png_path}")
    bmp_path.unlink()
except Exception as e:
    print(f"Conversion failed: {e}")
