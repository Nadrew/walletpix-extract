import argparse
from pathlib import Path


def main() -> None:
	parser = argparse.ArgumentParser(description="Split range dumps into slot_*.bin files.")
	parser.add_argument("--dump-dir", type=Path, default=Path("walletpix_dump"))
	args = parser.parse_args()

	dump_dir = args.dump_dir
	slot_dir = dump_dir / "slots"
	slot_dir.mkdir(parents=True, exist_ok=True)
	slot_idx = 0
	for path in sorted(dump_dir.glob("range_*.bin")):
		if path.name == "range_001E_001E.bin":
			continue
		data = path.read_bytes()
		n_blocks = len(data) // 256
		active = [
			i for i in range(n_blocks)
			if data[i * 256 : (i + 1) * 256] not in (b"\x00" * 256, b"\xFF" * 256)
		]
		if not active:
			continue

		spans = []
		s = p = active[0]
		for idx in active[1:]:
			if idx == p + 1:
				p = idx
			else:
				spans.append((s, p))
				s = p = idx
		spans.append((s, p))

		for s_blk, e_blk in spans:
			blob = data[s_blk * 256 : (e_blk + 1) * 256]
			n_blk = e_blk - s_blk + 1
			out = slot_dir / f"slot_{slot_idx:02d}_{path.stem}_b{s_blk:03X}-{e_blk:03X}_n{n_blk}.bin"
			out.write_bytes(blob)
			print(f"{out.name}: {len(blob)}B | head={blob[:16].hex()} | tail={blob[-16:].hex()}")
			slot_idx += 1
			
if __name__ == "__main__":
	main()