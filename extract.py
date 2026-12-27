import argparse
import ctypes
from pathlib import Path
import re
import shutil
import subprocess
import sys


def run_step(script: Path, args: list[str], cwd: Path) -> None:
	cmd = [sys.executable, str(script), *args]
	print(f"\n==> {' '.join(cmd)}")
	subprocess.run(cmd, cwd=str(cwd), check=True)


def normalize_device_path(device: str) -> tuple[str | None, str]:
	"""Return (root_path, device_path) for drive-letter inputs, or (None, device) otherwise."""
	m = re.match(r"^(?:\\\\\.\\)?([A-Za-z]):?\\?$", device.strip())
	if not m:
		return None, device
	letter = m.group(1).upper()
	return f"{letter}:\\", rf"\\.\{letter}:"


def verify_walletpix_label(device_path: str, expected: str = "WalletPix") -> tuple[bool, str]:
	root, _ = normalize_device_path(device_path)
	if not root:
		return False, "non-letter device path"

	buf = ctypes.create_unicode_buffer(261)
	ok = ctypes.windll.kernel32.GetVolumeInformationW(
		root, buf, len(buf), None, None, None, None, 0
	)
	if not ok:
		return False, f"GetVolumeInformationW failed (winerr={ctypes.get_last_error()})"
	return buf.value.lower() == expected.lower(), buf.value


def main() -> int:
	here = Path(__file__).resolve().parent
	parser = argparse.ArgumentParser(description="Run WalletPix recovery pipeline in 3 stages.")
	parser.add_argument("device", nargs="?", default=r"\\.\F:", help="Target device path (default: \\\\.\\F:)")
	parser.add_argument("--expected-label", type=str, default="WalletPix", help="Expected volume label")
	parser.add_argument(
		"--force-label",
		action="store_true",
		help="Proceed even if the volume label does not match (not recommended)",
	)
	parser.add_argument("--dump-dir", type=Path, default=here / "walletpix_dump", help="Dump root folder")
	parser.add_argument("--skip-extract", action="store_true", help="Reuse existing range_*.bin files")
	parser.add_argument("--skip-slots", action="store_true", help="Reuse existing slots/*.bin files")
	parser.add_argument("--clean-slots", action="store_true", help="Remove existing slots/*.bin before stage 2")
	parser.add_argument("--no-ca", action="store_true", help="Pass --no-ca to 1_dump.py")
	parser.add_argument("--ca-per-range", action="store_true", help="Pass --ca-per-range to 1_dump.py")
	parser.add_argument("--retries", type=int, default=3, help="Retries per block in 1_dump.py")
	parser.add_argument("--timeout", type=int, default=10, help="SPTD timeout in seconds")
	args = parser.parse_args()

	dump_dir = args.dump_dir.resolve()
	slot_dir = dump_dir / "slots"
	png_dir = dump_dir / "png_final"
	dump_dir.mkdir(parents=True, exist_ok=True)

	steps_dir = here / "steps"
	extract_script = steps_dir / "1_dump.py"
	slot_script = steps_dir / "2_dump2slot.py"
	png_script = steps_dir / "3_slot2png.py"

	try:
		if not args.skip_extract:
			_, target_device = normalize_device_path(args.device)
			matched, actual_label = verify_walletpix_label(args.device, args.expected_label)
			if not matched and not args.force_label:
				print(
					f"Refusing to extract: {args.device} label is {actual_label!r}, "
					f"expected {args.expected_label!r} (use --force-label to override).",
					file=sys.stderr,
				)
				return 2

			extract_args = [
				target_device,
				"--out",
				str(dump_dir),
				"--retries",
				str(args.retries),
				"--timeout",
				str(args.timeout),
			]
			if args.no_ca:
				extract_args.append("--no-ca")
			if args.ca_per_range:
				extract_args.append("--ca-per-range")
			run_step(extract_script, extract_args, cwd=here)

		if not args.skip_slots:
			if args.clean_slots and slot_dir.exists():
				shutil.rmtree(slot_dir)
			run_step(slot_script, ["--dump-dir", str(dump_dir)], cwd=here)

		run_step(
			png_script,
			["--slot-dir", str(slot_dir), "--out-dir", str(png_dir)],
			cwd=here,
		)
	except subprocess.CalledProcessError as exc:
		print(f"\nPipeline stopped: {Path(exc.cmd[1]).name} exited with code {exc.returncode}", file=sys.stderr)
		return exc.returncode

	print(f"\nFinished. PNGs are in {png_dir}")
	return 0


if __name__ == "__main__":
	raise SystemExit(main())