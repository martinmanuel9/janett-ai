// Compiles src/styles.css with Tailwind into the Dash assets folder, then
// copies the @fontsource files the CSS refers to next to it, so the browser
// loads fonts from the app instead of a CDN.
import { execFileSync } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, readFileSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const frontend = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const assets = resolve(frontend, "../src/janett_ai/ui/assets");
const css = join(assets, "janett.css");
const fontDir = join(assets, "files");

mkdirSync(assets, { recursive: true });
// Run the CLI's script with Node: on Windows, node_modules/.bin holds a .cmd file, which execFileSync can't run.
execFileSync(
  process.execPath,
  [join(frontend, "node_modules/@tailwindcss/cli/dist/index.mjs"), "-i", "src/styles.css", "-o", css, "--minify"],
  { cwd: frontend, stdio: "inherit" },
);

const fontSources = ["inter", "jetbrains-mono"].map((name) =>
  join(frontend, "node_modules/@fontsource", name, "files"),
);
const wanted = new Set(
  [...readFileSync(css, "utf8").matchAll(/url\(\.\/files\/([^)]+)\)/g)].map((m) => m[1]),
);

rmSync(fontDir, { recursive: true, force: true });
mkdirSync(fontDir);
for (const file of wanted) {
  const source = fontSources.map((dir) => join(dir, file)).find((path) => existsSync(path));
  if (!source) {
    throw new Error(`janett.css refers to ./files/${file}, but no @fontsource package has it.`);
  }
  copyFileSync(source, join(fontDir, file));
}
console.log(`Wrote ${css} and ${wanted.size} font files.`);
