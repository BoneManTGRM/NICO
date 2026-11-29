const requestedMode = process.env.NICO_REQUESTER_PILOT_ONLY ?? "0";
const pilotBuild = ["0", "1"].includes(requestedMode) ? requestedMode : "invalid";

/** @type {import('next').NextConfig} */
const nextConfig = {
  assetPrefix: pilotBuild === "1" ? "/requester/pilot-assets" : "",
  env: {NICO_REQUESTER_PILOT_BUILD: pilotBuild},
  // NICO does not use next/image. Disable the native optimizer so the optional
  // Sharp integration is never invoked at runtime; the lock still pins a patched
  // Sharp release to keep production dependency evidence clean.
  images: {
    unoptimized: true,
  },
};

module.exports = nextConfig;
