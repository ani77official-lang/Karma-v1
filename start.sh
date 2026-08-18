#!/bin/bash
# Karma AI — Start both Python and Node.js servers
echo "Starting Karma AI..."
echo "Python backend on port 5000..."
python app.py &
PYTHON_PID=$!
echo "Node.js frontend on port 3000..."
node server.js &
NODE_PID=$!
echo "Karma AI running!"
echo "Open: http://localhost:3000 (Node) or http://localhost:5000 (Python direct)"
echo "Press Ctrl+C to stop"
trap "kill $PYTHON_PID $NODE_PID 2>/dev/null" EXIT
wait
