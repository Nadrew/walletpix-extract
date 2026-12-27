import re
import numpy as np
from PIL import Image


import argparse
from pathlib import Path


def main() -> None:
	parser = argparse.ArgumentParser(description="Decode slot_*.bin files to PNG.")
	parser.add_argument("--slot-dir", type=Path, default=Path("walletpix_dump/slots"))
	parser.add_argument("--out-dir", type=Path, default=Path("walletpix_dump/png_final"))
	args = parser.parse_args()


	W, H = 128, 96
	FRAME_BYTES = W * H * 2  # 24576

	slot_dir = args.slot_dir
	out_dir = args.out_dir
	out_dir.mkdir(parents=True, exist_ok=True)


	def rgb565_be_to_image(raw_24576: bytes) -> Image.Image:
		px = np.frombuffer(raw_24576, dtype=">u2").reshape(H, W)
		r = ((px >> 11) & 0x1F) * 255 // 31
		g = ((px >> 5) & 0x3F) * 255 // 63
		b = (px & 0x1F) * 255 // 31
		rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
		return Image.fromarray(rgb, mode="RGB")


	count = 0
	for p in sorted(slot_dir.glob("slot_*.bin")):
		data = p.read_bytes()
		if len(data) < FRAME_BYTES:
			continue

		buf = data[:FRAME_BYTES]
		if len(set(buf[:1024])) <= 2 and len(set(buf[-1024:])) <= 2:
			continue

		m = re.match(r"^(slot_\d+)", p.stem)
		clean_name = m.group(1) if m else p.stem

		img = rgb565_be_to_image(buf)
		img.save(out_dir / f"{clean_name}.png")
		count += 1

	print(f"Wrote {count} PNGs to {out_dir}")
	
if __name__ == "__main__":
	main()