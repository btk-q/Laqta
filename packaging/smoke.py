"""smoke.py <folder with Laqta.exe>: prove the packaged app works before it is published.

Runs the real exe: its version, its self-test (every window, the player, the sound recogniser),
the health check and the laugh/shout recogniser on a real recording. Exits 1 on any failure.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def missing_runtime(folder: Path) -> list[tuple[str, str]]:
    """Visual C++ runtime DLLs that a shipped DLL imports but the app folder lacks. This PC has
    them all in System32, so the app runs here anyway; a friend's fresh Windows does not."""
    import pefile

    files = [p for p in folder.rglob("*") if p.suffix.lower() in (".dll", ".pyd") and p.stat().st_size]
    shipped = {p.name.lower() for p in files}
    missing = []
    for f in files:
        try:
            pe = pefile.PE(str(f), fast_load=True)
            pe.parse_data_directories([pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
        except pefile.PEFormatError:
            continue
        for entry in getattr(pe, "DIRECTORY_ENTRY_IMPORT", []):
            dll = entry.dll.decode().lower()
            if dll.startswith(("vcruntime", "msvcp", "vcomp", "concrt")) and dll not in shipped:
                missing.append((dll, str(f.relative_to(folder))))
    return missing


def main(folder: str) -> int:
    exe = Path(folder) / "Laqta.exe"
    work = Path(tempfile.mkdtemp(prefix="laqta-smoke-"))
    sys.path.insert(0, str(ROOT))
    import laqta

    def run(*args, timeout=180):
        # From another folder: a friend's copy is not started from the project.
        return subprocess.run([str(exe), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=work)

    problems = [f"{dll} is needed by {user} but not shipped (a fresh Windows lacks it)"
                for dll, user in missing_runtime(Path(folder))]
    version = run("--version")
    if version.stdout.strip() != f"laqta {laqta.__version__}":
        problems.append(f"--version said {version.stdout.strip()!r}, expected laqta {laqta.__version__}")
    report = work / "selftest.txt"
    test = run("selftest", "--out", str(report))
    text = report.read_text(encoding="utf-8") if report.exists() else test.stdout + test.stderr
    print(text)
    if test.returncode != 0 or "selftest OK" not in text:
        problems.append("selftest failed")
    heard = run("voice", str(ROOT / "tests/fixtures/voice/laugh.ogg"), "--track", "1")
    if "laugh" not in heard.stdout:
        problems.append(f"the recogniser did not hear the laugh: {heard.stdout[-200:]!r} {heard.stderr[-200:]!r}")
    diag = run("diagnose", "--out", str(work / "d.zip"))
    if not (work / "d.zip").exists():
        problems.append(f"diagnose wrote no file: {diag.stderr[-200:]!r}")
    for problem in problems:
        print("SMOKE FAILED:", problem)
    print("smoke test:", "FAILED" if problems else "passed")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
