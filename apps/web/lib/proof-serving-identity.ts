import {createHash} from "node:crypto";

// Called only with the successful upstream response to this proof read.
export function setProofServingIdentity(headers: Headers, railway: string | null | undefined): void {
  const sha = process.env.VERCEL_GIT_COMMIT_SHA;
  const deployment = process.env.VERCEL_DEPLOYMENT_ID;
  if (process.env.VERCEL !== "1" || process.env.VERCEL_ENV !== "production"
      || !sha || !/^[0-9a-f]{40}$/.test(sha)
      || !deployment || !/^dpl_[A-Za-z0-9_-]{1,120}$/.test(deployment)
      || !railway || !/^[0-9a-f]{40}\.[0-9a-f]{64}$/.test(railway)
      || railway.slice(0, 40) !== sha) return;

  const frontend = createHash("sha256").update(deployment, "ascii").digest("hex");
  headers.set("X-NICO-Proof-Identity", [sha, frontend, railway.slice(41)].join("."));
}
