"""Replay browser checks with the backend's actual Windows Job and scrubbed worker environment."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    sys.path.insert(0, str(ROOT / "backend"))
    from neveai.utils.artifact_edit import _job, RUNTIME

    with tempfile.TemporaryDirectory(prefix="neve production job ") as scratch:
        env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR")}
        env.update(dict.fromkeys(("TMP", "TEMP", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA"), scratch))
        # Wait for EOF before loading the suite, as the bridge waits to assign its Job before sending HTML.
        code = "for await(const _ of process.stdin){};await import('./test/browser-check.test.mjs');"
        args = [ROOT / "tools/nodejs/node.exe", "--no-global-search-paths", "--max-old-space-size=384",
                "--input-type=module", "-e", code]
        with subprocess.Popen(args, cwd=RUNTIME, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            job = _job(proc.pid)
            try:
                stdout, _ = proc.communicate(b"", timeout=90)
            finally:
                job.Close()
            sys.stdout.buffer.write(stdout)
            if proc.returncode:
                raise SystemExit(proc.returncode)
        if list(Path(scratch).iterdir()):
            raise AssertionError("Disposable browser profile or downloads left behind")


if __name__ == "__main__":
    main()
