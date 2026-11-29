// The asset prefix is compiled into the frontend. Refuse to forward traffic if
// the serving mode disagrees with the build that delivered the requester page.
export function requesterMode(): "ordinary" | "pilot" | undefined {
  const serving = process.env.NICO_REQUESTER_PILOT_ONLY ?? "0";
  const built = process.env.NICO_REQUESTER_PILOT_BUILD ?? "0";
  if (serving === "0" && built === "0") return "ordinary";
  if (serving === "1" && built === "1" && process.env.NICO_REQUESTER_HANDOFF_ENABLED === "1") return "pilot";
}
