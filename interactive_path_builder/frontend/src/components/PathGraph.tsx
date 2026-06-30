/** Path DAG visualization using React Flow.
 * Shows parent-child branch relationships with rich node info.
 */

import { useCallback, useEffect, useMemo } from 'react';
import ReactFlow, {
  Background,
  Controls,
  MiniMap,
  Node,
  Edge,
  NodeProps,
  Handle,
  Position,
  useNodesState,
  useEdgesState,
  MarkerType,
} from 'reactflow';
import 'reactflow/dist/style.css';
import { api } from '../api/client';
import { useStore, STATUS_COLORS } from '../store';

// ── Edge color/style by split mode ─────────────────────────────────────

const EDGE_STYLE: Record<string, { stroke: string; dash: string; label: string }> = {
  normal:      { stroke: '#4CAF50', dash: '',     label: 'normal' },
  clip_branch: { stroke: '#FF9800', dash: '6,4',  label: 'clip' },
  seed:        { stroke: '#1976D2', dash: '',     label: 'seed' },
  site_0001:   { stroke: '#FF9800', dash: '6,4',  label: 'site' },
  site_0002:   { stroke: '#E91E63', dash: '6,4',  label: 'site' },
  site_0003:   { stroke: '#9C27B0', dash: '6,4',  label: 'site' },
};

// ── Node Component ──────────────────────────────────────────────────────

function PathNode({ data }: NodeProps) {
  const status = data.status || 'ACTIVE';
  const color = STATUS_COLORS[status] || '#999';
  const isSelected = data.selected || false;
  const isRoot = data.isRoot || false;
  const compact = data.compact || false;

  return (
    <div
      style={{
        padding: compact ? '4px 8px' : '8px 14px',
        borderRadius: compact ? 5 : 8,
        border: isSelected ? `3px solid #1976D2` : `2px solid ${color}`,
        background: isSelected ? '#E3F2FD' : '#fff',
        fontSize: compact ? 9 : 11,
        minWidth: compact ? 100 : 150,
        textAlign: 'center',
        cursor: 'pointer',
        boxShadow: isSelected ? '0 2px 8px rgba(25,118,210,0.3)' : '0 1px 3px rgba(0,0,0,0.1)',
      }}
    >
      <Handle type="target" position={Position.Left} style={{ opacity: 0 }} />
      <div style={{ fontWeight: 700, fontSize: compact ? 10 : 12, color: isRoot ? '#1976D2' : '#333' }}>
        {data.label}
      </div>
      {data.final_ref_len > 0 && (
        <div style={{ fontSize: compact ? 8 : 10, color: '#388E3C', fontWeight: 600, marginTop: 1 }}>
          {(data.final_ref_len / 1000).toFixed(1)}kb
        </div>
      )}
      <div style={{
        marginTop: 3, fontSize: compact ? 7 : 9, padding: '1px 6px', borderRadius: 8,
        background: status === 'BRANCHED' ? '#FFF3E0' :
                    status.includes('STOP') ? '#FFEBEE' :
                    status === 'ACTIVE' ? '#E8F5E9' : '#f5f5f5',
        color: status === 'BRANCHED' ? '#E65100' :
               status.includes('STOP') ? '#C62828' :
               status === 'ACTIVE' ? '#2E7D32' : '#999',
        fontWeight: 600,
      }}>
        {data.end_round ? `${data.end_round}r` : `-`}
        {' · '}
        {status.replace(/_/g, ' ')}
      </div>
      <Handle type="source" position={Position.Right} style={{ opacity: 0 }} />
    </div>
  );
}

const nodeTypes = { pathNode: PathNode };

// ── Main Component ──────────────────────────────────────────────────────

interface Props {
  compact?: boolean;
  highlightPathId?: string | null;
}

export default function PathGraph({ compact = false, highlightPathId = null }: Props) {
  const {
    projectId,
    graph,
    setGraph,
    setStepperPathId,
    setError,
  } = useStore();

  const [nodes, setNodes, onNodesChange] = useNodesState([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState([]);

  // Fetch graph
  useEffect(() => {
    (async () => {
      try {
        const g = await api.getGraph(projectId);
        setGraph(g);
      } catch (e: any) {
        setError(e.message);
      }
    })();
  }, [projectId]);

  // Convert to React Flow format
  const flowNodes = useMemo<Node[]>(() => {
    if (!graph) return [];
    const hasParent = new Set(graph.edges.map(e => e.target));
    return graph.nodes.map((n) => ({
      id: n.id,
      type: 'pathNode',
      position: { x: 0, y: 0 },
      data: {
        label: n.label,
        status: n.status,
        final_ref_len: n.final_ref_len,
        end_round: n.end_round,
        current_round: n.end_round,
        selected: n.id === highlightPathId,
        isRoot: !hasParent.has(n.id),
        compact,
      },
    }));
  }, [graph, highlightPathId, compact]);

  const flowEdges = useMemo<Edge[]>(() => {
    if (!graph) return [];
    return graph.edges.map((e) => {
      const mode = e.split_mode || 'normal';
      const style = EDGE_STYLE[mode] || EDGE_STYLE.normal;
      return {
        id: e.id,
        source: e.source,
        target: e.target,
        type: 'default',
        animated: mode === 'clip_branch' || mode?.startsWith('site'),
        markerEnd: { type: MarkerType.ArrowClosed, width: 18, height: 18, color: style.stroke },
        style: {
          stroke: style.stroke,
          strokeWidth: mode === 'clip_branch' || mode?.startsWith('site') ? 2 : 1.5,
          strokeDasharray: style.dash || undefined,
        },
        label: style.label !== 'normal' ? style.label : '',
        labelStyle: { fontSize: 9, fill: style.stroke, fontWeight: 600 },
        labelBgStyle: { fill: '#fff', fillOpacity: 0.9 },
      };
    });
  }, [graph]);

  // Tree layout
  useEffect(() => {
    if (!graph || graph.nodes.length === 0) return;

    const children = new Map<string, string[]>();
    graph.nodes.forEach(n => children.set(n.id, []));

    const hasParent = new Set<string>();
    graph.edges.forEach(e => {
      children.get(e.source)?.push(e.target);
      hasParent.add(e.target);
    });

    const roots = graph.nodes.filter(n => !hasParent.has(n.id)).map(n => n.id);

    // Assign layer (depth) via BFS
    const depthMap = new Map<string, number>();
    const queue = roots.map(id => ({ id, depth: 0 }));
    for (const { id, depth } of queue) {
      depthMap.set(id, Math.max(depthMap.get(id) || 0, depth));
      for (const child of children.get(id) || []) {
        queue.push({ id: child, depth: depth + 1 });
      }
    }

    // Count per layer
    const layerNodes = new Map<number, string[]>();
    for (const [id, depth] of depthMap) {
      const list = layerNodes.get(depth) || [];
      list.push(id);
      layerNodes.set(depth, list);
    }

    const HORIZONTAL_GAP = compact ? 150 : 220;
    const VERTICAL_GAP = compact ? 20 : 40;
    const NODE_HEIGHT = compact ? 60 : 100;

    const positions: Record<string, { x: number; y: number }> = {};

    for (const [depth, ids] of layerNodes) {
      const totalHeight = ids.length * (NODE_HEIGHT + VERTICAL_GAP) - VERTICAL_GAP;
      ids.forEach((id, i) => {
        positions[id] = {
          x: depth * HORIZONTAL_GAP,                          // layers go left→right
          y: i * (NODE_HEIGHT + VERTICAL_GAP) - totalHeight / 2,  // siblings go top→bottom
        };
      });
    }

    setNodes(flowNodes.map(n => ({
      ...n,
      position: positions[n.id] || n.position,
    })));
    setEdges(flowEdges);
  }, [graph]);

  // Click handler
  const onNodeClick = useCallback(
    (_: any, node: Node) => {
      setStepperPathId(node.id);
    },
    []
  );

  return (
    <div style={{ width: '100%', height: '100%', position: 'relative' }}>
      {!compact && (
        <>
          {/* Legend */}
          <div style={{
            position: 'absolute', top: 10, left: 10, zIndex: 10,
            background: '#fff', borderRadius: 6, padding: '8px 12px',
            border: '1px solid #e0e0e0', fontSize: 10, boxShadow: '0 1px 3px rgba(0,0,0,0.08)',
          }}>
            <div style={{ fontWeight: 700, marginBottom: 4, color: '#555' }}>Legend</div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 2 }}>
              <div style={{ width: 20, height: 2, background: '#4CAF50' }} />
              <span>normal extension</span>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <div style={{ width: 20, height: 2, background: '#FF9800', borderTop: '2px dashed #FF9800' }} />
              <span>clip branch</span>
            </div>
          </div>

          {/* Node count badge */}
          <div style={{
            position: 'absolute', top: 10, right: 10, zIndex: 10,
            background: '#fff', borderRadius: 6, padding: '4px 10px',
            border: '1px solid #e0e0e0', fontSize: 10,
            fontWeight: 600, color: '#666',
          }}>
            {graph?.nodes.length || 0} paths
          </div>
        </>
      )}

      <ReactFlow
        nodes={nodes}
        edges={edges}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onNodeClick={onNodeClick}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: compact ? 0.2 : 0.5 }}
        attributionPosition="bottom-left"
        minZoom={compact ? 0.2 : 0.1}
        maxZoom={3}
      >
        <Background color="#f0f0f0" gap={compact ? 30 : 20} />
        {!compact && <Controls showInteractive={false} />}
        <MiniMap
          nodeStrokeColor="#888"
          nodeColor={(n: any) => STATUS_COLORS[n.data?.status] || '#999'}
          nodeBorderRadius={4}
          style={{ height: compact ? 60 : 100 }}
        />
      </ReactFlow>
    </div>
  );
}
