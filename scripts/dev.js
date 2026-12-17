const { spawn, spawnSync } = require("node:child_process");
const net = require("node:net");
const path = require("node:path");

const rootDirectory = path.resolve(__dirname, "..");
const commandShell = process.env.ComSpec || "cmd.exe";
const isWindows = process.platform === "win32";
const serviceScripts = ["start_backend.bat", "start_frontend.bat"];
// Ports the services bind; both must be free before starting. `owner` recognises this
// project's own dev server, so a leftover from an earlier session can be stopped safely.
const servicePorts = [
  { port: 8000, name: "backend (uvicorn)", owner: /uvicorn\s+main:app\b/i },
  { port: 5173, name: "frontend (vite)", owner: /\bvite\b/i },
];
// The cmd.exe wrappers this script starts; part of a leftover tree when still alive.
const wrapperPattern = /start_(backend|frontend)\.bat/i;
const services = new Set();
let stopping = false;
let exitCode = 0;

// Each service runs as cmd.exe -> python/node. Killing only cmd.exe leaves uvicorn/vite
// running as orphans that keep holding their ports, so the whole process tree is stopped.
function killTree(service) {
  if (!service.pid || service.exitCode !== null) {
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

function startServices() {
  for (const script of serviceScripts) {
    const service = spawn(
      commandShell,
      // Absolute path: when NoDefaultCurrentDirectoryInExePath is set (VS Code / some shells
      // set it), cmd.exe does not search the current directory, so a bare `call script.bat`
      // fails with "not recognized" and the launcher stops both services.
      ["/d", "/s", "/c", `"call "${path.join(rootDirectory, script)}""`],
      {
        cwd: rootDirectory,
        stdio: "inherit",
        windowsHide: true,
        windowsVerbatimArguments: true,
      },
    );

    services.add(service);

    service.on("error", (error) => {
      console.error(`Failed to start ${script}: ${error.message}`);
      stop(1);
    });

    service.on("exit", (code, signal) => {
      services.delete(service);

      if (!stopping) {
        console.error(
          `${script} exited${signal ? ` due to ${signal}` : ` with code ${code}`}.`,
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
  const rows = JSON.parse(result.stdout || "[]");
  return new Map((Array.isArray(rows) ? rows : [rows]).map((p) => [p.ProcessId, p]));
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
        "Close that program (or run stop.bat), then run `npm run dev` again.",
    );
    process.exitCode = 1;
    return;
  }

  startServices();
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
