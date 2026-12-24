// Preserve same-origin session cookies and OAuth callback paths.
const backend = process.env.BACKEND_URL?.trim().replace(/\/$/, "");
if (backend && (new URL(backend).origin !== backend || !backend.startsWith("https://"))) {
  throw new Error("BACKEND_URL must be an HTTPS origin with no path");
}
export const config = {
  framework: "vite",
  rewrites: backend
    ? ["api", "auth"].map((prefix) => ({
        source: `/${prefix}/:path*`,
        destination: `${backend}/${prefix}/:path*`,
      }))
    : [],
};
