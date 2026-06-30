#!/bin/bash
# Start the mtDNA Path Extender (Demo A: Read-only Replay)

echo "=== Starting mtDNA Path Extender ==="
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Kill any existing instances
pkill -f "uvicorn main:app" 2>/dev/null || true
pkill -f "vite" 2>/dev/null || true
sleep 1

# Start backend
echo "[1/2] Starting FastAPI backend on port 8765..."
PATH="$HOME/.local/bin:$PATH" \
  /home/yding/core_abg_sandbox/opt/miniconda3/bin/python3 -m uvicorn main:app \
  --host 0.0.0.0 --port 8765 \
  --app-dir "$SCRIPT_DIR/backend" \
  --log-level info &
BACKEND_PID=$!

# Wait for backend to be ready
sleep 2
if curl -s http://localhost:8765/api/health > /dev/null 2>&1; then
    echo "  ✓ Backend is running"
else
    echo "  ✗ Backend failed to start"
    exit 1
fi

# Start frontend
echo "[2/2] Starting Vite dev server on port 5173..."
cd "$SCRIPT_DIR/frontend"
npx vite --host 0.0.0.0 --port 5173 &
FRONTEND_PID=$!

sleep 3
if curl -s -o /dev/null -w "%{http_code}" http://localhost:5173/ | grep -q 200; then
    echo "  ✓ Frontend is running"
else
    echo "  ✗ Frontend failed to start"
fi

echo ""
echo "=== Ready! ==="
echo "  Frontend: http://localhost:5173"
echo "  Backend:  http://localhost:8765"
echo "  Docs:     http://localhost:8765/docs"
echo ""
echo "Usage:"
echo "  1. Open http://localhost:5173 in browser"
echo "  2. The app auto-indexes the data"
echo "  3. Click a path node on the graph"
echo "  4. Select a round to see BAM + candidates"
echo "  5. Click a candidate for stitch preview"
echo ""
echo "Press Ctrl+C to stop all services."

trap "kill $BACKEND_PID $FRONTEND_PID 2>/dev/null; exit 0" SIGINT SIGTERM
wait
