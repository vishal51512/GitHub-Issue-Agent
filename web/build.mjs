import { build } from "vite";

process.env.VITE_PREVIEW_ONLY = String(
  process.env.VERCEL === "1" && !process.env.BACKEND_URL?.trim(),
);
await build();
