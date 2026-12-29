const { spawn, spawnSync } = require("node:child_process");
const net = require("node:net");
const path = require("node:path");

const fs = require("node:fs");

const rootDirectory = path.resolve(__dirname, "..");
const backendDirectory = path.join(rootDirectory, "backend");
const frontendDirectory = path.join(rootDirectory, "frontend");
const commandShell = process.env.ComSpec || "cmd.exe";
const isWindows = process.platform === "win32";

// The backend's virtual environment interpreter (backend/venv or backend/.venv).
function findBackendPython() {
  const relative = isWindows ? path.join("Scripts", "python.exe") : path.join("bin", "python");
  for (const venv of ["venv", ".venv"]) {
    const candidate = path.join(backendDirectory, venv, relative);
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }
  return null;
}

// How each service is started. npm is a .cmd shim on Windows, so it runs through cmd.exe.
function serviceDefinitions(python) {
  return [
    {
      name: "backend",
      cwd: backendDirectory,
      command: python,
      args: [
        "-m",
        "uvicorn",
        "main:app",
        "--reload",
        "--reload-exclude",
        "venv",
        "--reload-exclude",
        ".venv",
        "--reload-exclude",
        "scratch",
        "--reload-exclude",
        ".pytest_cache",
        "--reload-exclude",
        "__pycache__",
        "--host",
        "0.0.0.0",
        "--port",
        "8000",
      ],
      verbatim: false,
    },
    {
      name: "frontend",
      cwd: frontendDirectory,
      command: isWindows ? commandShell : "npm",
      args: isWindows ? ["/d", "/s", "/c", "\"npm run dev\""] : ["run", "dev"],
      verbatim: isWindows,
    },
  ];
}
// Ports the services bind; both must be free before starting. `owner` recognises this
// project's own dev server, so a leftover from an earlier session can be stopped safely.
const servicePorts = [
  { port: 8000, name: "backend (uvicorn)", owner: /uvicorn\s+main:app\b/i },
  { port: 5173, name: "frontend (vite)", owner: /\bvite\b/i },
];
// The npm / cmd.exe wrappers this script starts; part of a leftover tree when still alive.
const wrapperPattern = /\bnpm(-cli\.js)?"?\s+run\s+dev\b/i;
const services = new Set();
let stopping = false;
let exitCode = 0;

// Each service runs as cmd.exe -> python/node. Killing only cmd.exe leaves uvicorn/vite
// running as orphans that keep holding their ports, so the whole process tree is stopped.
function killTree(service) {
  if (!service.pid || service.exitCode !== null || service.signalCode !== null) {
    return;
  }
  if (isWindows) {
    spawnSync("taskkill", ["/pid", String(service.pid), "/T", "/F"], { stdio: "ignore", windowsHide: true });
  } else {
    service.kill("SIGTERM");
  }
}

function stop(code) {
  if (stopping) {
    return;
  }

  stopping = true;
  exitCode = code;

  for (const service of services) {
    killTree(service);
  }

  if (services.size === 0) {
    process.exitCode = exitCode;
  }
}

function isPortInUse(port) {
  return new Promise((resolve) => {
    const socket = net.connect({ port, host: "127.0.0.1" });
    socket.setTimeout(1000);
    socket.once("connect", () => {
      socket.destroy();
      resolve(true);
    });
    socket.once("timeout", () => {
      socket.destroy();
      resolve(false);
    });
    socket.once("error", () => resolve(false));
  });
}

function startServices(definitions) {
  for (const definition of definitions) {
    const service = spawn(definition.command, definition.args, {
      cwd: definition.cwd,
      stdio: ["ignore", "inherit", "inherit"],
      windowsHide: true,
      windowsVerbatimArguments: definition.verbatim,
    });

    services.add(service);

    service.on("error", (error) => {
      console.error(`Failed to start ${definition.name}: ${error.message}`);
      stop(1);
    });

    service.on("exit", (code, signal) => {
      services.delete(service);

      if (!stopping) {
        console.error(
          `${definition.name} exited${signal ? ` due to ${signal}` : ` with code ${code}`}.`,
        );
        stop(code || 1);
      } else if (services.size === 0) {
        process.exitCode = exitCode;
      }
    });
  }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function listeningPid(port) {
  const result = spawnSync("netstat", ["-ano", "-p", "TCP"], { encoding: "utf8", windowsHide: true });
  for (const line of (result.stdout || "").split(/\r?\n/)) {
    const cols = line.trim().split(/\s+/);
    if (cols.length >= 5 && cols[3] === "LISTENING" && cols[1].endsWith(`:${port}`)) {
      return Number(cols[4]);
    }
  }
  return null;
}

function processTable() {
  const result = spawnSync(
    "powershell",
    ["-NoProfile", "-NonInteractive", "-Command",
      "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Compress"],
    { encoding: "utf8", windowsHide: true, maxBuffer: 64 * 1024 * 1024 },
  );
  if (result.error || result.status !== 0 || !result.stdout) {
    return new Map();
  }
  try {
    const rows = JSON.parse(result.stdout);
    return new Map((Array.isArray(rows) ? rows : [rows]).map((p) => [p.ProcessId, p]));
  } catch {
    return new Map();
  }
}

// Finds the top of a leftover dev-server tree that owns `port`, or explains why not.
function findLeftover(port, owner) {
  const pid = listeningPid(port);
  if (!pid) {
    return { error: "the process holding it could not be identified" };
  }
  const table = processTable();
  const listener = table.get(pid);
  if (!listener || !owner.test(listener.CommandLine || "")) {
    return { error: `it is used by another program (PID ${pid}: ${listener ? listener.CommandLine || "unknown" : "unknown"})` };
  }
  let top = listener;
  for (let parent = table.get(top.ParentProcessId); parent; parent = table.get(parent.ParentProcessId)) {
    const cmd = parent.CommandLine || "";
    if (!owner.test(cmd) && !wrapperPattern.test(cmd)) {
      break;
    }
    top = parent;
  }
  return { pid: top.ProcessId };
}

// Frees a port held by this project's own dev server left over from an earlier session.
async function freePort({ port, name, owner }) {
  if (!(await isPortInUse(port))) {
    return null;
  }
  if (!isWindows) {
    return `port ${port} (${name}) is already in use`;
  }
  const leftover = findLeftover(port, owner);
  if (leftover.error) {
    return `port ${port} (${name}) is already in use: ${leftover.error}`;
  }
  console.log(`Stopping leftover ${name} from a previous dev session (PID ${leftover.pid}) on port ${port}...`);
  spawnSync("taskkill", ["/pid", String(leftover.pid), "/T", "/F"], { stdio: "ignore", windowsHide: true });
  for (let i = 0; i < 20; i++) {
    if (!(await isPortInUse(port))) {
      return null;
    }
    await sleep(250);
  }
  return `port ${port} (${name}) is still in use after stopping PID ${leftover.pid}`;
}

async function main() {
  const problems = [];
  const python = findBackendPython();
  if (!python) {
    problems.push(
      "  - no Python virtual environment in backend/venv or backend/.venv " +
        "(create one: cd backend && python -m venv venv && venv\\Scripts\\pip install -r requirements.txt)",
    );
  }
  if (!fs.existsSync(path.join(frontendDirectory, "node_modules"))) {
    problems.push("  - frontend dependencies are not installed (run: cd frontend && npm install)");
  }
  for (const servicePort of servicePorts) {
    const problem = await freePort(servicePort);
    if (problem) {
      problems.push(`  - ${problem}`);
    }
  }
  if (problems.length > 0) {
    console.error(
      "Cannot start:\n" +
        `${problems.join("\n")}\n` +
        "Fix the above, then run `npm run dev` again.",
    );
    process.exitCode = 1;
    return;
  }

  startServices(serviceDefinitions(python));
}

process.on("SIGINT", () => stop(130));
process.on("SIGTERM", () => stop(143));
// Closing the terminal window sends SIGHUP on Windows; stop the services instead of orphaning them.
process.on("SIGHUP", () => stop(129));
process.on("exit", () => {
  for (const service of services) {
    killTree(service);
  }
});

main();
