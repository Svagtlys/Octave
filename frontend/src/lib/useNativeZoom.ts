import { useEffect } from 'react';

/**
 * Temporarily drop the app's html{zoom} (see index.html) so password
 * managers anchor their dropdown correctly — their popups misplace under
 * CSS zoom. Use on credential-entry screens only; the reading UI keeps
 * its zoom.
 */
export function useNativeZoom(): void {
  useEffect(() => {
    const prev = document.documentElement.style.zoom;
    document.documentElement.style.zoom = '';
    return () => {
      document.documentElement.style.zoom = prev;
    };
  }, []);
}
