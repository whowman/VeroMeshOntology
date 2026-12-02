// The licence of every package bundled into graph.min.js (runtime dependencies only).
const fs = require("fs");
const path = require("path");
const lock = require("./package-lock.json");
const out = ["Third-party software in graph.min.js (the VeroMesh Model map). All are MIT-licensed.\n"];
const names = Object.keys(lock.packages)
  .filter((p) => p.startsWith("node_modules/") && !lock.packages[p].dev)
  .map((p) => p.slice("node_modules/".length))
  .sort();
for (const name of names) {
  const dir = path.join(__dirname, "node_modules", name);
  const pkg = JSON.parse(fs.readFileSync(path.join(dir, "package.json"), "utf8"));
  const file = fs.readdirSync(dir).find((f) => /^licen[cs]e/i.test(f));
  out.push(`=== ${name} ${pkg.version} (${pkg.license})\n`);
  out.push(file ? fs.readFileSync(path.join(dir, file), "utf8").trim() + "\n" : `${pkg.license}; no licence file in the package.\n`);
  if (pkg.license !== "MIT") throw new Error(`${name} is ${pkg.license}, not MIT: check docs/licensing.md`);
}
process.stdout.write(out.join("\n"));
