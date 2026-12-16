"""Development server: `python dev_server.py main:app --reload ...`, with the same options as uvicorn.

On Windows uvicorn restarts after a code change by sending Ctrl+C, which Windows gives to every program in
the same terminal. In the terminal of VS Code that also stopped the frontend and the launcher, and in other
consoles the restart never finished. Here only the server's own process is ended.
"""
import sys

import uvicorn
from uvicorn._subprocess import get_subprocess
from uvicorn.supervisors.basereload import BaseReload


def _restart(self: BaseReload) -> None:
    self.process.terminate()
    self.process.join()
    self.process = get_subprocess(config=self.config, target=self.target, sockets=self.sockets)
    self.process.start()


if __name__ == "__main__":  # the server's process imports this file again
    if sys.platform == "win32":
        BaseReload.restart = _restart
    uvicorn.main()
