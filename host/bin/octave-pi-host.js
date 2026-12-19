#!/usr/bin/env node
// Octave device host — CLI entry. Cross-platform (Windows/macOS/Linux);
// requires Node only. See src/cli.js.
import { main } from "../src/cli.js";

main(process.argv.slice(2)).catch((err) => {
  console.error(`\noctave-pi-host: ${err.message ?? err}`);
  process.exit(1);
});
