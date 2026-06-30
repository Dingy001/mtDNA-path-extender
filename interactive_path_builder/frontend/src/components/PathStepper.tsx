/** Path Stepper — step through rounds of a single path one by one.
 *  Shows round info, candidate reads, and clip summary for the current round.
 */

import { useEffect } from 'react';
import { api } from '../api/client';
import { useStore } from '../store';

const fmtKb = (bp: number) => bp ? `${(bp / 1000).toFixed(1)}kb` : '—';
const fmtPct = (v: number) => `${(v * 100).toFixed(1)}%`;

export default function PathStepper() {
  const {
    projectId,
    stepperPathId,
    stepperRounds,
    stepperRoundNo,
    stepperRoundDetail,
    stepperCandidates,
    setStepperPathId,
    setStepperRounds,
    setStepperRoundNo,
    setStepperRoundDetail,
    setStepperCandidates,
    setError,
  } = useStore();

  // When stepperPathId changes, fetch rounds + load round 0
  useEffect(() => {
    if (!stepperPathId) return;
    let cancelled = false;
    (async () => {
      try {
        const rounds = await api.getRounds(projectId, stepperPathId);
        if (cancelled) return;
        setStepperRounds(rounds);
        // Find first round with BAM, or default to 0
        const firstWithBam = rounds.find(r => r.bam);
        const initialRound = firstWithBam ? firstWithBam.round_no : (rounds[0]?.round_no ?? 0);
        setStepperRoundNo(initialRound);
        // Load round detail + candidates
        const [detail, candidates] = await Promise.all([
          api.getRoundDetail(projectId, stepperPathId, initialRound),
          api.getCandidates(projectId, stepperPathId, initialRound),
        ]);
        if (cancelled) return;
        setStepperRoundDetail(detail);
        setStepperCandidates(candidates);
      } catch (e: any) {
        if (!cancelled) setError(e.message);
      }
    })();
    return () => { cancelled = true; };
  }, [stepperPathId]);

  // When stepperRoundNo changes, load that round's detail + candidates
  useEffect(() => {
    if (!stepperPathId || stepperRoundNo == null) return;
    let cancelled = false;
    (async () => {
      try {
        const [detail, candidates] = await Promise.all([
          api.getRoundDetail(projectId, stepperPathId, stepperRoundNo),
          api.getCandidates(projectId, stepperPathId, stepperRoundNo),
        ]);
        if (cancelled) return;
        setStepperRoundDetail(detail);
        setStepperCandidates(candidates);
      } catch (e: any) {
        if (!cancelled) setError(e.message);
      }
    })();
    return () => { cancelled = true; };
  }, [stepperRoundNo]);

  const goPrev = () => {
    if (stepperRoundNo > 0) setStepperRoundNo(stepperRoundNo - 1);
  };

  const goNext = () => {
    const maxRound = stepperRounds.length > 0
      ? Math.max(...stepperRounds.map(r => r.round_no))
      : 0;
    if (stepperRoundNo < maxRound) setStepperRoundNo(stepperRoundNo + 1);
  };

  if (!stepperPathId) {
    return (
      <div style={{
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        height: '100%', color: '#999', fontSize: 13,
      }}>
        Select a path from the tree to start stepping through rounds.
      </div>
    );
  }

  if (stepperRounds.length === 0) {
    return (
      <div style={{
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        height: '100%', color: '#999', fontSize: 13,
      }}>
        Loading rounds for {stepperPathId}...
      </div>
    );
  }

  const maxRound = Math.max(...stepperRounds.map(r => r.round_no));
  const roundNumbers = stepperRounds.map(r => r.round_no).sort((a, b) => a - b);
  const cs = stepperRoundDetail?.candidate_selection || [];

  return (
    <div style={{ height: '100%', overflow: 'auto', fontSize: 12 }}>
      {/* ── Stepper controls ─────────────────────────────────── */}
      <div style={{
        display: 'flex', alignItems: 'center', gap: 10,
        padding: '8px 12px', background: '#fafafa',
        borderBottom: '1px solid #eee', position: 'sticky', top: 0, zIndex: 2,
      }}>
        <button onClick={goPrev} disabled={stepperRoundNo <= (roundNumbers[0] ?? 0)}
          style={btnStyle}>
          ◀ Prev
        </button>

        <span style={{ fontWeight: 700, fontSize: 13, color: '#1976D2', minWidth: 120, textAlign: 'center' }}>
          Round {stepperRoundNo} / {maxRound}
        </span>

        <button onClick={goNext} disabled={stepperRoundNo >= maxRound}
          style={btnStyle}>
          Next ▶
        </button>

        {/* Progress dots */}
        <div style={{ display: 'flex', gap: 2, alignItems: 'center', flex: 1, overflow: 'auto', justifyContent: 'center' }}>
          {roundNumbers.map(rn => {
            const rd = stepperRounds.find(r => r.round_no === rn);
            const hasBam = rd?.bam;
            const dirName = rd?.ref_fa ? rd.ref_fa.split('/')[0] : `round_${String(rn).padStart(2, '0')}`;
            return (
              <button
                key={rn}
                onClick={() => setStepperRoundNo(rn)}
                title={`Round ${rn} — ${dirName}${hasBam ? '' : ' (no BAM)'}`}
                style={{
                  width: rn === stepperRoundNo ? 18 : 10,
                  height: rn === stepperRoundNo ? 18 : 10,
                  borderRadius: '50%',
                  border: 'none',
                  cursor: 'pointer',
                  background: rn === stepperRoundNo ? '#1976D2'
                    : hasBam ? '#4CAF50'
                    : '#ccc',
                  flexShrink: 0,
                  transition: 'all 0.15s',
                  padding: 0,
                }}
              />
            );
          })}
        </div>
      </div>

      <div style={{ padding: '8px 12px' }}>
        {/* ── Path identity bar ───────────────────────────────── */}
        <div style={{
          display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10,
          flexWrap: 'wrap',
        }}>
          <span style={{ fontWeight: 700, fontSize: 14, color: '#333' }}>
            {stepperPathId}
          </span>
          {stepperRounds.length > 0 && (
            <span style={{
              padding: '2px 8px', borderRadius: 10, fontSize: 10, fontWeight: 600,
              background: '#E8F5E9', color: '#2E7D32',
            }}>
              {stepperRounds.length} rounds
            </span>
          )}
        </div>

        {/* ── Round info card ─────────────────────────────────── */}
        {stepperRoundDetail && (
          <div style={{
            padding: '10px 14px', background: '#F5F5F5', borderRadius: 8,
            border: '1px solid #E0E0E0', marginBottom: 10,
          }}>
            {(() => {
              const curRound = stepperRounds.find(r => r.round_no === stepperRoundNo);
              const dirName = curRound?.ref_fa
                ? curRound.ref_fa.split('/')[0]  // first path segment is the round dir name
                : `round_${String(stepperRoundNo).padStart(2, '0')}`;

              const cs = stepperRoundDetail.candidate_selection || [];
              const repRead = curRound?.accepted_rep_read || '';
              const built = cs.find(c => c.status === 'BUILT') || cs[0];

              if (built && (built.ref_len || built.tail_len || built.mode)) {
                // Old format with candidate_selection data
                const prevRefLen = (built.ref_len || 0) - (built.tail_len || 0);
                return (
                  <>
                    <div style={{ fontWeight: 700, fontSize: 13, color: '#1976D2', marginBottom: 8 }}>
                      Round {stepperRoundNo} Summary
                      <span style={{ fontSize: 9, color: '#999', marginLeft: 8, fontWeight: 400 }}>
                        {dirName}
                      </span>
                    </div>
                    <div style={{ display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '2px 16px', fontSize: 11 }}>
                      <span style={{ color: '#888' }}>Mode:</span>
                      <span style={{ fontWeight: 600 }}>
                        <span style={{
                          padding: '1px 6px', borderRadius: 3, fontSize: 10,
                          background: built.mode === 'clip_branch' ? '#FFF3E0' : '#E8F5E9',
                          color: built.mode === 'clip_branch' ? '#E65100' : '#2E7D32',
                        }}>
                          {built.mode || 'normal'}
                        </span>
                        {built.source_clip_site && (
                          <span style={{ color: '#999', marginLeft: 6 }}>site: {built.source_clip_site}</span>
                        )}
                      </span>
                      <span style={{ color: '#888' }}>Rep Read:</span>
                      <span style={{ fontFamily: 'monospace', fontSize: 10 }}>{built.rep_read || '—'}</span>
                      <span style={{ color: '#888' }}>Prev Ref:</span>
                      <span>{fmtKb(prevRefLen > 0 ? prevRefLen : 0)}</span>
                      <span style={{ color: '#888' }}>+Tail:</span>
                      <span style={{ fontWeight: 700, color: '#D32F2F' }}>+{(built.tail_len || 0).toLocaleString()} bp</span>
                      <span style={{ color: '#888' }}>New Ref:</span>
                      <span style={{ fontWeight: 700 }}>{fmtKb(built.ref_len || 0)}</span>
                    </div>
                  </>
                );
              } else {
                // New roundtree format — show what we have
                return (
                  <>
                    <div style={{ fontWeight: 700, fontSize: 13, color: '#1976D2', marginBottom: 8 }}>
                      Round {stepperRoundNo}
                      <span style={{ fontSize: 9, color: '#999', marginLeft: 8, fontWeight: 400 }}>
                        {dirName}
                      </span>
                    </div>
                    <div style={{ display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '2px 16px', fontSize: 11 }}>
                      {stepperRoundNo === 0 ? (
                        <span style={{ color: '#888', gridColumn: '1 / -1', fontStyle: 'italic' }}>
                          Seed round — initial reference from seed read.
                        </span>
                      ) : repRead ? (
                        <>
                          <span style={{ color: '#888' }}>Rep Read:</span>
                          <span style={{ fontFamily: 'monospace', fontSize: 10 }}>{repRead}</span>
                        </>
                      ) : (
                        <span style={{ color: '#888', gridColumn: '1 / -1', fontStyle: 'italic' }}>
                          Extension round (no detailed candidate data available)
                        </span>
                      )}
                    </div>
                  </>
                );
              }
            })()}
          </div>
        )}

        {/* ── Candidate reads table ──────────────────────────── */}
        <div style={{ marginBottom: 10 }}>
          <div style={{
            fontWeight: 700, fontSize: 11, color: '#666',
            marginBottom: 6, textTransform: 'uppercase', letterSpacing: 0.5,
          }}>
            Candidate Reads ({stepperCandidates.length})
          </div>

          {stepperCandidates.length === 0 ? (
            <div style={{ color: '#999', fontSize: 11, padding: '8px 0', fontStyle: 'italic' }}>
              {stepperRoundDetail?.has_candidates
                ? 'No candidate reads for this round.'
                : 'Roundtree format — candidate reads table not available. Refer to IGV for BAM evidence.'}
            </div>
          ) : (
            <div style={{ overflow: 'auto', maxHeight: 200 }}>
              <table style={{
                width: '100%', borderCollapse: 'collapse', fontSize: 10,
                fontFamily: 'monospace',
              }}>
                <thead>
                  <tr style={{ background: '#fafafa', position: 'sticky', top: 0 }}>
                    <th style={thStyle}>#</th>
                    <th style={thStyle}>Score</th>
                    <th style={thStyle}>Read ID</th>
                    <th style={thStyle}>Tail</th>
                    <th style={thStyle}>Identity</th>
                    <th style={thStyle}>Aln Len</th>
                    <th style={thStyle}>MAPQ</th>
                  </tr>
                </thead>
                <tbody>
                  {stepperCandidates.slice(0, 20).map((c, i) => (
                    <tr key={c.id || i} style={{
                      background: c.is_accepted ? '#E3F2FD' : i % 2 === 0 ? '#fff' : '#fafafa',
                    }}>
                      <td style={tdStyle}>{i + 1}{c.is_accepted ? ' ★' : ''}</td>
                      <td style={tdStyle}>{c.score?.toFixed(1)}</td>
                      <td style={{ ...tdStyle, maxWidth: 160, overflow: 'hidden', textOverflow: 'ellipsis' }}>
                        {c.read_id}
                      </td>
                      <td style={tdStyle}>{c.tail_len.toLocaleString()}</td>
                      <td style={tdStyle}>{fmtPct(c.identity)}</td>
                      <td style={tdStyle}>{c.aln_len.toLocaleString()}</td>
                      <td style={tdStyle}>{c.mapq}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* ── Clip summary ────────────────────────────────────── */}
        {stepperRoundDetail?.clip_summary && stepperRoundDetail.clip_summary.length > 0 && (
          <div>
            <div style={{
              fontWeight: 700, fontSize: 11, color: '#666',
              marginBottom: 6, textTransform: 'uppercase', letterSpacing: 0.5,
            }}>
              Clip Summary
            </div>
            <div style={{
              display: 'flex', gap: 12, flexWrap: 'wrap',
              padding: '8px 12px', background: '#FAFAFA', borderRadius: 6,
              border: '1px solid #E0E0E0',
            }}>
              {stepperRoundDetail.clip_summary.map(cs => (
                <div key={cs.metric} style={{
                  display: 'flex', flexDirection: 'column', alignItems: 'center',
                  padding: '4px 12px', background: '#fff', borderRadius: 4,
                  border: '1px solid #eee', minWidth: 80,
                }}>
                  <span style={{ fontSize: 18, fontWeight: 700, color: '#1976D2' }}>
                    {cs.count ?? '—'}
                  </span>
                  <span style={{ fontSize: 9, color: '#999', textTransform: 'uppercase' }}>
                    {cs.metric.replace(/_/g, ' ')}
                  </span>
                  {cs.ratio != null && (
                    <span style={{ fontSize: 9, color: '#666' }}>
                      {fmtPct(cs.ratio)}
                    </span>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

const btnStyle: React.CSSProperties = {
  padding: '5px 14px', fontSize: 11, fontWeight: 600,
  background: '#1976D2', color: '#fff', border: 'none',
  borderRadius: 5, cursor: 'pointer',
};

const thStyle: React.CSSProperties = {
  padding: '3px 6px', textAlign: 'right', borderBottom: '2px solid #e0e0e0',
  fontSize: 9, fontWeight: 600, color: '#666', whiteSpace: 'nowrap',
};

const tdStyle: React.CSSProperties = {
  padding: '2px 6px', textAlign: 'right', borderBottom: '1px solid #f0f0f0',
  whiteSpace: 'nowrap',
};
