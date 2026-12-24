const requestedMode = process.env.NICO_REQUESTER_PILOT_ONLY ?? "0";
const pilotBuild = ["0", "1"].includes(requestedMode) ? requestedMode : "invalid";

/** @type {import('next').NextConfig} */
const nextConfig = {
  // Retired launchers must never render their selectors or submit a legacy run.
  async redirects() {
    const retired = [
      "services", "easy", "guided-workflow", "start-job", "scanner-workflow",
      "refresh-full-evidence", "mid-assessment", "full-run",
    ];
    return ["", "/es"].flatMap(prefix => retired.map(page => ({
      source: prefix + "/" + page,
      destination: prefix + "/assessment",
      permanent: false,
    })));
  },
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
