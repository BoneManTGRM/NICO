"use client";

import {usePathname} from "next/navigation";
import type {ReactNode} from "react";

// The pilot's requester page supplies its own bilingual controls and link to
// Comprehensive. Keep the full workspace available on its existing routes.
export default function RequesterPilotShell({children}: {children: ReactNode}) {
  const path = usePathname();
  if (path === "/requester/assessment" || path === "/es/requester/assessment") return null;
  return children;
}
