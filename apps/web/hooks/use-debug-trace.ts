"use client";
// Settings → Developer → "Show debug trace" (ROADMAP B3). A per-browser convenience, so it lives in
// localStorage; every access is wrapped because storage can be blocked (private windows).
import { useCallback, useEffect, useState } from "react";

const KEY = "campuspilot.debugTrace.v1";

function read(): boolean {
  try {
    return localStorage.getItem(KEY) === "1";
  } catch {
    return false;
  }
}

export function useDebugTrace(): [boolean, (on: boolean) => void] {
  const [on, setOn] = useState(false);

  // Read once in the browser (never during server rendering).
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setOn(read());
  }, []);

  const update = useCallback((value: boolean) => {
    setOn(value);
    try {
      if (value) localStorage.setItem(KEY, "1");
      else localStorage.removeItem(KEY);
    } catch {
      /* storage blocked: the switch still works until the tab closes */
    }
  }, []);

  return [on, update];
}
