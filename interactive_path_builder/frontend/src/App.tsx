/** Demo A: Path Stepper — step through rounds of a single path.
 *  Layout: PathTree (sidebar) | PathStepper (center) | IGVView (right)
 *          DAG Overview (collapsible bottom strip)
 */

import { useEffect, useState } from 'react';
import { api } from './api/client';
import { useStore } from './store';
import PathTree from './components/PathTree';
import PathStepper from './components/PathStepper';
import IGVView from './components/IGVView';
import PathGraph from './components/PathGraph';
import ErrorBoundary from './components/ErrorBoundary';
import './App.css';

export default function App() {
  const {
    loading, error,
    setLoading, setError,
    projectId, setProjectId,
    stepperPathId,
    stepperRoundNo,
    setStepperRoundDetail,
  } = useStore();

  const [dagVisible, setDagVisible] = useState(true);

  // 10s loading timeout
  useEffect(() => {
    if (!loading) return;
    const timer = setTimeout(() => setLoading(false), 10000);
    return () => clearTimeout(timer);
  }, [loading]);

  // Global error handler
  useEffect(() => {
    const handler = (event: ErrorEvent) => {
      console.error('GLOBAL ERROR:', event.error?.message || event.message, event.error?.stack);
      setError(`Runtime: ${event.error?.message || event.message}`);
    };
    window.addEventListener('error', handler);
    return () => window.removeEventListener('error', handler);
  }, []);

  // Auto-index
  useEffect(() => {
    (async () => {
      try {
        setLoading(true);
        const result = await api.autoIndex();
        if (result.project_id) setProjectId(result.project_id);
      } catch (e: any) {
        setError(e.message);
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  // BAM regeneration
  const [regeneratingBam, setRegeneratingBam] = useState(false);

  const handleRegenerateBam = async () => {
    if (!stepperPathId || stepperRoundNo == null) return;
    setRegeneratingBam(true);
    try {
      const result = await api.regenerateBam(projectId, stepperPathId, stepperRoundNo);
      if (result.regenerated) {
        const detail = await api.getRoundDetail(projectId, stepperPathId, stepperRoundNo);
        setStepperRoundDetail(detail);
      }
    } catch (e: any) {
      setError(e.message);
    } finally {
      setRegeneratingBam(false);
    }
  };

  return (
    <div className="app-container">
      {loading && (
        <div className="loading-overlay">
          <div className="spinner" />
          <span>Loading...</span>
        </div>
      )}

      {error && (
        <div className="error-toast">
          <span>{error}</span>
          <button onClick={() => setError(null)} className="dismiss-btn">×</button>
        </div>
      )}

      <header className="app-header">
        <h1>mtDNA Path Extender</h1>
        <span className="subtitle">Demo A — Round-by-Round Path Stepper</span>
      </header>

      <div className="main-grid">
        {/* Left: Path Tree sidebar */}
        <div className="panel panel-tree">
          <ErrorBoundary><PathTree /></ErrorBoundary>
        </div>

        {/* Center: Path Stepper */}
        <div className="panel panel-stepper">
          <ErrorBoundary><PathStepper /></ErrorBoundary>
        </div>

        {/* Right: IGV */}
        <div className="panel panel-igv">
          <div className="panel-title">
            Reads Alignment
            {stepperPathId && stepperRoundNo != null && (
              <span style={{ fontWeight: 400, color: '#999', marginLeft: 8 }}>
                {stepperPathId} · Round {stepperRoundNo}
              </span>
            )}
          </div>
          <div className="panel-body">
            <ErrorBoundary>
              <IGVView
                onRegenerateBam={handleRegenerateBam}
                isRegenerating={regeneratingBam}
              />
            </ErrorBoundary>
          </div>
        </div>
      </div>

      {/* Bottom: DAG Overview (collapsible) */}
      <div className="dag-overview">
        <div className="dag-header" onClick={() => setDagVisible(!dagVisible)}>
          <span>{dagVisible ? '▾' : '▸'} Overview Map</span>
          <span style={{ fontSize: 10, color: '#999', fontWeight: 400 }}>
            {stepperPathId ? `Current: ${stepperPathId}` : 'Click a path in the tree to start'}
          </span>
        </div>
        {dagVisible && (
          <div className="dag-body">
            <ErrorBoundary>
              <PathGraph compact highlightPathId={stepperPathId} />
            </ErrorBoundary>
          </div>
        )}
      </div>
    </div>
  );
}
