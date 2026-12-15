// Generates the Dash Python package for the components in src/lib/components.
//
// dash-generate-components writes into a directory named after the package,
// relative to the working directory, so it runs here in a staging directory
// (frontend/janett_ui, where webpack already wrote the bundle). The staged
// package then replaces src/janett_ui. The generator runs with the Dash
// version that uv.lock pins and the Python that .python-version names,
// through uvx, so the build needs no project venv.
import { execFileSync } from "node:child_process";
import { copyFileSync, cpSync, existsSync, readFileSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const frontend = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const staging = join(frontend, "janett_ui");
const target = resolve(frontend, "../src/janett_ui");

// Exit with the child's status instead of a Node stack trace.
function run(command, args) {
  try {
    execFileSync(command, args, { cwd: frontend, stdio: "inherit" });
  } catch (error) {
    console.error(`${command} failed with status ${error.status}.`);
    process.exit(error.status || 1);
  }
}

const python = readFileSync(resolve(frontend, "../.python-version"), "utf8").trim();
const lock = readFileSync(resolve(frontend, "../uv.lock"), "utf8");
const dash = lock.match(/\[\[package\]\]\r?\nname = "dash"\r?\nversion = "([^"]+)"/);
if (!dash) {
  throw new Error("uv.lock has no dash package, so the Dash version is unknown.");
}
if (!existsSync(join(staging, "janett_ui.min.js"))) {
  throw new Error("Run `npm run build:js` first: the staged bundle is missing.");
}

run("uvx", [
  "--python",
  python,
  "--from",
  `dash==${dash[1]}`,
  "--with",
  "pyyaml",
  "dash-generate-components",
  "./src/lib/components",
  "janett_ui",
  "-p",
  "package-info.json",
]);
copyFileSync(join(frontend, "python/__init__.py"), join(staging, "__init__.py"));
copyFileSync(join(frontend, "LICENSE-magicui"), join(staging, "LICENSE-magicui"));

rmSync(target, { recursive: true, force: true });
cpSync(staging, target, { recursive: true });
rmSync(staging, { recursive: true, force: true });
console.log(`Wrote ${target} with Dash ${dash[1]}.`);
