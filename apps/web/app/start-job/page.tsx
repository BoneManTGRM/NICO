import {redirect} from "next/navigation";
import {notFound} from "next/navigation";

export default async function StartJobRedirectPage({searchParams}: {
  searchParams: Promise<{expected_commit_sha?: string | string[]; run_id?: string | string[]}>;
}) {
  const {expected_commit_sha: requested, run_id: runId} = await searchParams;
  if (requested === undefined) redirect("/assessment?tier=express#assessment");

  // Only carry the immutable revision into the existing authorized intake.
  // A malformed or repeated pin must never turn into a default-branch run.
  const commit = typeof requested === "string" ? requested.trim().toLowerCase() : "";
  if (runId !== undefined || !/^[0-9a-f]{40}$/.test(commit) || commit === "0".repeat(40)) notFound();
  // A pinned start must not resume an unrelated browser reservation.
  redirect(`/assessment?tier=comprehensive&new_assessment=1&expected_commit_sha=${commit}#assessment`);
}
