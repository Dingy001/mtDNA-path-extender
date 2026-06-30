/** IGV.js integration — always shows BAM for the stepper's current round.
 *  Uses a single persistent container; internal state managed via useEffect.
 */

import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import { useStore } from '../store';

declare global {
  interface Window {
    igv: any;
  }
}

function loadIgvScript(): Promise<void> {
  return new Promise((resolve, reject) => {
    if (window.igv) { resolve(); return; }
    const script = document.createElement('script');
    script.src = 'https://cdn.jsdelivr.net/npm/igv@latest/dist/igv.min.js';
    script.onload = () => resolve();
    script.onerror = () => reject(new Error('Failed to load IGV.js CDN'));
    document.head.appendChild(script);
  });
}

interface Props {
  onRegenerateBam?: () => void;
  isRegenerating?: boolean;
}

export default function IGVView({ onRegenerateBam, isRegenerating = false }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const browserRef = useRef<any>(null);
  const [loadState, setLoadState] = useState<'loading' | 'loaded' | 'error'>('loading');
  const [loadError, setLoadError] = useState<string | null>(null);
  const { stepperRoundDetail } = useStore();
  const prevBamRef = useRef<string | null>(null);

  // Load IGV.js script once
  useEffect(() => {
    loadIgvScript()
      .then(() => setLoadState('loaded'))
      .catch((e: Error) => { setLoadError(e.message); setLoadState('error'); });
  }, []);

  // Manage IGV browser — create/destroy only when BAM changes
  useEffect(() => {
    if (loadState !== 'loaded') return;
    const container = containerRef.current;
    if (!container) return;

    const bam = stepperRoundDetail?.bam;
    const refFa = stepperRoundDetail?.ref_fa;

    // If same BAM as before, skip
    if (bam && bam === prevBamRef.current) return;

    // Destroy old browser
    if (browserRef.current) {
      try { browserRef.current.remove(); } catch (_) {}
      browserRef.current = null;
    }
    prevBamRef.current = null;

    // Clear container
    while (container.firstChild) container.removeChild(container.firstChild);

    if (!bam || !refFa) {
      const msg = document.createElement('div');
      msg.style.cssText = 'display:flex;align-items:center;justify-content:center;height:100%;color:#999;font-size:13px;text-align:center;padding:20px;';
      if (!stepperRoundDetail) {
        msg.textContent = 'Select a path and round to view BAM coverage';
      } else if (!refFa) {
        msg.textContent = `No reference available for round ${stepperRoundDetail.round_no}`;
      } else if (!bam) {
        msg.textContent = `BAM not available for round ${stepperRoundDetail.round_no}`;
        // Show regenerate button
        if (onRegenerateBam) {
          const btn = document.createElement('button');
          btn.textContent = isRegenerating ? 'Regenerating...' : 'Regenerate BAM';
          btn.disabled = isRegenerating;
          btn.style.cssText = 'margin-top:10px;padding:6px 16px;font-size:12px;background:#1976D2;color:#fff;border:none;border-radius:4px;cursor:pointer;';
          btn.onclick = onRegenerateBam;
          msg.appendChild(document.createElement('br'));
          msg.appendChild(btn);
        }
      }
      container.appendChild(msg);
      return;
    }

    // Show loading
    const loadingMsg = document.createElement('div');
    loadingMsg.textContent = 'Loading BAM...';
    loadingMsg.style.cssText = 'display:flex;align-items:center;justify-content:center;height:100%;color:#666;font-size:13px;';
    container.appendChild(loadingMsg);

    let cancelled = false;
    (async () => {
      try {
        const resp = await fetch(api.assetUrl(refFa), { headers: { Range: 'bytes=0-200' } });
        const text = await resp.text();
        const headerLine = text.split('\n')[0].trim();
        const refName = headerLine.startsWith('>') ? headerLine.slice(1).split(/\s+/)[0] : 'ref';
        if (cancelled) return;

        if (container.contains(loadingMsg)) container.removeChild(loadingMsg);

        const browser = await window.igv.createBrowser(container, {
          genome: 'custom',
          locus: `${refName}:1-30000`,
          reference: {
            id: refName, name: refName,
            fastaURL: api.assetUrl(refFa),
            indexURL: api.assetUrl(stepperRoundDetail.ref_fai || refFa.replace('.fa', '.fa.fai')),
          },
          tracks: [{
            name: 'Reads',
            url: api.assetUrl(bam),
            indexURL: api.assetUrl(stepperRoundDetail.bai || bam + '.bai'),
            format: 'bam', type: 'alignment', height: 300,
            colorBy: 'strand', showMismatches: false, visibilityWindow: 5000,
          }],
        });
        if (cancelled) { try { browser.remove(); } catch (_) {} return; }
        browserRef.current = browser;
        prevBamRef.current = bam;
      } catch (err: any) {
        if (!cancelled) {
          while (container.firstChild) container.removeChild(container.firstChild);
          const errDiv = document.createElement('div');
          errDiv.style.cssText = 'display:flex;align-items:center;justify-content:center;height:100%;color:#D32F2F;font-size:13px;text-align:center;padding:20px;';
          errDiv.textContent = `IGV error: ${err.message || 'Unknown'}`;
          container.appendChild(errDiv);
        }
      }
    })();

    return () => {
      cancelled = true;
      if (browserRef.current) { try { browserRef.current.remove(); } catch (_) {} browserRef.current = null; }
    };
  }, [stepperRoundDetail, loadState]);

  // CDN error
  if (loadState === 'error') {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', height: '100%', color: '#D32F2F', fontSize: 13, padding: 20, textAlign: 'center' }}>
        <div style={{ fontWeight: 700, marginBottom: 8 }}>IGV.js CDN unavailable</div>
        <div style={{ fontSize: 11, color: '#999' }}>{loadError}</div>
      </div>
    );
  }

  // CDN loading
  if (loadState === 'loading') {
    return (
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100%', color: '#666', fontSize: 13, gap: 8 }}>
        <div style={{ width: 14, height: 14, border: '2px solid #e0e0e0', borderTopColor: '#1976D2', borderRadius: '50%', animation: 'spin 0.6s linear infinite' }} />
        Loading IGV.js...
      </div>
    );
  }

  // Always render the container — internal state managed by useEffect
  return (
    <div ref={containerRef} style={{ width: '100%', height: '100%', background: '#fff' }} />
  );
}
