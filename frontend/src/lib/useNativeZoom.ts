import { useEffect } from 'react';

/**
 * Temporarily drop the app's html{zoom} (see index.html) so password
 * managers anchor their dropdown correctly — their popups misplace under
 * CSS zoom. Use on credential-entry screens only; the reading UI keeps
 * its zoom.
 */
export function useNativeZoom(): void {
  useEffect(() => {
    const el = document.documentElement;
    const prevZoom = el.style.zoom;
    const prevVar = el.style.getPropertyValue('--ui-zoom');
    // '' would fall back to the FROZEN CSS rule — pin 1 explicitly so
    // the credential screen actually renders at native scale.
    el.style.zoom = '1';
    el.style.setProperty('--ui-zoom', '1');
    return () => {
      if (prevZoom) el.style.zoom = prevZoom;
      else el.style.removeProperty('zoom');
      if (prevVar) el.style.setProperty('--ui-zoom', prevVar);
      else el.style.removeProperty('--ui-zoom');
    };
  }, []);
}
