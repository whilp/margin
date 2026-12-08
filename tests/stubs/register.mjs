// node --import ./tests/stubs/register.mjs: Herdr's modules ("herdr",
// "gpui-kit", "gpui-base") resolve to the stand-ins in this folder, so
// tests/main.test.js can load the real view in Node.
import { register } from "node:module";
register("./hooks.mjs", import.meta.url);
