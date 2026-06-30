/** Path tree sidebar — shows all paths in a collapsible tree structure.
 *  Click a path to select it for the stepper.
 */

import { useEffect, useMemo, useState } from 'react';
import { api } from '../api/client';
import { useStore, STATUS_COLORS } from '../store';
import type { GraphData, GraphNode } from '../types';

interface TreeNode {
  id: string;
  label: string;
  status: string;
  endRound: number;
  finalRefLen: number;
  children: TreeNode[];
}

function buildTree(graph: GraphData): TreeNode[] {
  const nodeMap = new Map<string, GraphNode>(graph.nodes.map(n => [n.id, n]));
  const childrenMap = new Map<string, GraphNode[]>();
  for (const n of graph.nodes) childrenMap.set(n.id, []);
  for (const e of graph.edges) {
    const list = childrenMap.get(e.source);
    if (list) list.push(nodeMap.get(e.target)!);
  }
  // Find roots (nodes with no incoming edge)
  const hasParent = new Set(graph.edges.map(e => e.target));
  const roots = graph.nodes.filter(n => !hasParent.has(n.id));

  function toTreeNode(n: GraphNode): TreeNode {
    return {
      id: n.id,
      label: n.label,
      status: n.status,
      endRound: n.end_round || 0,
      finalRefLen: n.final_ref_len || 0,
      children: (childrenMap.get(n.id) || []).map(toTreeNode),
    };
  }

  return roots.map(toTreeNode);
}

export default function PathTree() {
  const { projectId, stepperPathId, setStepperPathId, graph, setGraph, setError } = useStore();
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());

  // Fetch graph on mount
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

  const tree = useMemo(() => (graph ? buildTree(graph) : []), [graph]);

  const toggleCollapse = (id: string) => {
    setCollapsed(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleSelect = (id: string) => {
    setStepperPathId(id);
  };

  const fmtKb = (bp: number) => (bp ? `${(bp / 1000).toFixed(1)}kb` : '');

  const renderNode = (node: TreeNode, depth: number) => {
    const isSelected = stepperPathId === node.id;
    const isCollapsed = collapsed.has(node.id);
    const hasChildren = node.children.length > 0;
    const color = STATUS_COLORS[node.status] || '#999';

    return (
      <div key={node.id}>
        <div
          onClick={() => handleSelect(node.id)}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 4,
            padding: '3px 6px',
            paddingLeft: 12 + depth * 16,
            cursor: 'pointer',
            background: isSelected ? '#E3F2FD' : 'transparent',
            borderLeft: isSelected ? '3px solid #1976D2' : '3px solid transparent',
            fontSize: 11,
            userSelect: 'none',
            transition: 'background 0.1s',
          }}
        >
          {/* Expand/collapse toggle */}
          {hasChildren ? (
            <span
              onClick={(e) => { e.stopPropagation(); toggleCollapse(node.id); }}
              style={{
                cursor: 'pointer',
                width: 14,
                fontSize: 10,
                color: '#999',
                flexShrink: 0,
              }}
            >
              {isCollapsed ? '▸' : '▾'}
            </span>
          ) : (
            <span style={{ width: 14, flexShrink: 0 }} />
          )}

          {/* Status dot */}
          <span style={{
            width: 7, height: 7, borderRadius: '50%',
            background: color, flexShrink: 0,
          }} />

          {/* Label */}
          <span style={{
            fontWeight: isSelected ? 700 : 400,
            color: isSelected ? '#1976D2' : '#333',
            flex: 1,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}>
            {node.label}
          </span>

          {/* End round / ref length */}
          <span style={{ fontSize: 9, color: '#999', flexShrink: 0 }}>
            {node.endRound > 0 ? `R${node.endRound}` : ''}
            {node.finalRefLen > 0 ? ` ${fmtKb(node.finalRefLen)}` : ''}
          </span>
        </div>

        {/* Children */}
        {hasChildren && !isCollapsed && (
          <div>
            {node.children.map(child => renderNode(child, depth + 1))}
          </div>
        )}
      </div>
    );
  };

  return (
    <div style={{ height: '100%', overflow: 'auto', fontSize: 11 }}>
      <div style={{
        padding: '6px 10px',
        fontWeight: 700,
        color: '#555',
        borderBottom: '1px solid #eee',
        background: '#fafafa',
        fontSize: 10,
        textTransform: 'uppercase',
        letterSpacing: 0.5,
        position: 'sticky',
        top: 0,
        zIndex: 1,
      }}>
        Paths ({tree.length > 0 ? graph?.nodes.length : 0})
      </div>
      {tree.length === 0 ? (
        <div style={{ padding: 12, color: '#999', textAlign: 'center' }}>
          Loading...
        </div>
      ) : (
        tree.map(node => renderNode(node, 0))
      )}
    </div>
  );
}
