/** @type {import('next').NextConfig} */
const SNAPSHOT = ["./public/snapshot/**/*"];

const nextConfig = {
  reactStrictMode: true,
  // Snapshot mode (EVENTWEFT_DATA_MODE=snapshot) reads public/snapshot/ with node:fs while rendering. Tracing the files
  // into every page's server function makes them available on Vercel, where /network and /validation render per request.
  outputFileTracingIncludes: {
    "/": SNAPSHOT,
    "/evidence": SNAPSHOT,
    "/network": SNAPSHOT,
    "/validation": SNAPSHOT,
    "/trace": SNAPSHOT,
  },
};

export default nextConfig;
