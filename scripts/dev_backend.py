"""Own the backend listener so Uvicorn can share it with Windows reload workers."""

import json
from pathlib import Path
import sys

import uvicorn

try:
    # Private Uvicorn APIs: the Windows reloader must restart workers without a
    # shared console. Fail clearly if a Uvicorn upgrade moves them.
    from uvicorn._subprocess import get_subprocess
    from uvicorn.supervisors import ChangeReload
except ImportError as error:  # pragma: no cover - depends on the installed Uvicorn
    raise SystemExit(
        f"Uvicorn {uvicorn.__version__} no longer provides the reload APIs used for "
        f"Windows development ({error}). Install a compatible uvicorn version."
    ) from error


class WindowsReload(ChangeReload):
    def restart(self):
        # Uvicorn's CTRL_C_EVENT restart requires an interactive shared console.
        # Stop only the worker; retain the listener so reload keeps the same URL.
        self.process.terminate()
        self.process.join(timeout=5)
        if self.process.is_alive():
            self.process.kill()
            self.process.join()
        self.process = get_subprocess(config=self.config, target=self.target, sockets=self.sockets)
        self.process.start()


def main():
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    config = uvicorn.Config(
        "app:app", host="127.0.0.1", port=int(sys.argv[1]), reload=True,
        reload_dirs=[str(root)],
        reload_excludes=["frontend/**", "notebooks/**", "tests/**", "scripts/**"],
    )
    sock = config.bind_socket()
    print("DATACART_READY " + json.dumps({"url": f"http://127.0.0.1:{sock.getsockname()[1]}"}), flush=True)
    try:
        WindowsReload(config, target=uvicorn.Server(config).run, sockets=[sock]).run()
    finally:
        sock.close()


if __name__ == "__main__":
    main()
