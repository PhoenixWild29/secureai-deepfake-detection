"use client";

import { useUser } from "@clerk/nextjs";
import { useEffect, useRef } from "react";
import { mergeLegalAcceptanceUserId } from "../lib/legal-acceptance";

/**
 * After signup, Clerk copies unsafeMetadata onto the User before the user id is known to
 * our form. On first authenticated load, stamp userId onto the stored acceptance record.
 */
export function LegalAcceptanceRecorder() {
  const { isLoaded, isSignedIn, user } = useUser();
  const inFlight = useRef(false);

  useEffect(() => {
    if (!isLoaded || !isSignedIn || !user || inFlight.current) {
      return;
    }
    const next = mergeLegalAcceptanceUserId(
      user.unsafeMetadata as Record<string, unknown>,
      user.id,
    );
    if (!next) {
      return;
    }
    inFlight.current = true;
    void user
      .update({ unsafeMetadata: next })
      .catch(() => {
        // Best-effort stamp; signup already stored timestamp + document versions.
      })
      .finally(() => {
        inFlight.current = false;
      });
  }, [isLoaded, isSignedIn, user]);

  return null;
}
