const { spawn } = require("node:child_process");
const path = require("node:path");

const rootDirectory = path.resolve(__dirname, "..");
const commandShell = process.env.ComSpec || "cmd.exe";
const serviceScripts = ["start_backend.bat", "start_frontend.bat"];
const services = new Set();
let stopping = false;
let exitCode = 0;

function stop(code) {
  if (stopping) {
    return;
  }

  stopping = true;
  exitCode = code;

  for (const service of services) {
    service.kill();
  }

  if (services.size === 0) {
    process.exitCode = exitCode;
  }
}

for (const script of serviceScripts) {
  const service = spawn(
    commandShell,
    ["/d", "/s", "/c", `call ${script}`],
    {
      cwd: rootDirectory,
      stdio: "inherit",
      windowsHide: true,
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

process.on("SIGINT", () => stop(130));
process.on("SIGTERM", () => stop(143));
