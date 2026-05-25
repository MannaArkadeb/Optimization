# Vehicle Routing Optimization

## Project Overview
This project provides a complete pipeline for solving vehicle routing and pickup scheduling problems. It ingests testcases (Excel files), runs multiple solver engines to generate feasible routing plans, compares solver outputs, and exposes results through a simple web interface for upload, visualization, and report download.

## Real-world Problem
Many businesses need to assign mobile workers (drivers, couriers, technicians) to geographically distributed tasks while respecting time windows, vehicle capacities, employee skills and preferences, and task precedence. This project helps optimize such routing and assignment decisions to increase on-time performance, reduce travel cost, and make better use of available employees.

## How to use
├── requirements.txt
Prerequisites
- Python 3.10+ installed (this project used `c:/python314/python.exe` during development)
- Node.js and npm for the web frontend/backend

Install Python dependencies (from the repository root):

```
pip install -r requirements.txt
```

Frontend build (development):

```
cd web/frontend
npm install
npm run dev
```

Backend (development):

```
cd web/backend
npm install
npm run dev
```

Run solvers directly (examples):

```
python solve_ortools.py --input TestCases/TestCase_TC01.xlsx --output results/results_ortools.json
python solve_alns.py --input TestCases/TestCase_TC01.xlsx --output results/results_alns.json
python solve_greedy.py --input TestCases/TestCase_TC01.xlsx --output results/results_greedy.json

# Generate comparison summary for all testcases
python compare_solvers.py --results-dir results --testcases-dir TestCases --output results/comparison_summary.json
```

Using the web UI
- Open the frontend (typically at http://localhost:5173/) after starting the frontend dev server.
- Use the upload form to upload an `.xlsx` testcase file and click the optimize/solve action.
- Wait for the job to complete; results and a single consolidated report download will be available.

## Tech stack
- Python: solver implementations and comparison scripts
- OR-Tools: exact/CP-SAT based routing model (`solve_ortools.py`)
- ALNS: Adaptive Large Neighborhood Search heuristic (`solve_alns.py`)
- Plain Python greedy heuristics (`solve_greedy.py`)
- Node.js / Express: backend API orchestrating solver runs and file serving
- React (Vite): frontend UI for uploads, progress and results
- JSON / Excel (`openpyxl`): input and output interchange formats

## Algorithms used and approach
- OR-Tools (routing model): Uses Google OR-Tools routing solver with time and capacity dimensions, optional disjunctions (penalties for unassigned tasks), and precedence constraints. This solver produces high-quality, feasibility-focused solutions and is used as the primary exact/optimized baseline.
- ALNS (metaheuristic): Uses Adaptive Large Neighborhood Search with a set of destroy and repair operators (random removal, route removal, greedy repair, regret repair). ALNS explores large neighborhoods and accepts non-improving moves under a simulated annealing acceptance criterion to escape local optima; it is useful when problem size or constraints make exact solving slow.
- Greedy heuristic: Deterministic constructive heuristic that sorts employees/tasks by composite priority (deadline, preference, proximity) and fills routes greedily. This is a fast baseline for comparison and serves as a fallback when other solvers take longer.

Overall approach
- Parse input Excel testcases into an internal scenario representation (employees, vehicles, tasks, time windows, distances).
- Run three solver strategies (OR-Tools, ALNS, Greedy) to generate routing plans and metrics.
- Compare solver outputs using business metrics: number assigned, number reached within deadline (on-time), total cost, and employee usage.
- Present the best (business-preferred) solution in the web UI and provide a single downloadable consolidated report (zip/JSON) for record-keeping.

## Outputs
- `results/results_ortools.json` — OR-Tools solution outputs
- `results/results_alns.json` — ALNS solution outputs
- `results/results_greedy.json` — Greedy solution outputs
- `results/comparison_summary.json` — Comparison summary and aggregated business metrics

## Project structure
The repository is organized for clarity between data, solver scripts, and the web UI. Example structure:

```
Optimisation/
├── TestCases/
│   ├── TestCase_TC01.xlsx
│   ├── TestCase_TC02.xlsx
│   ├── TestCase_TC03.xlsx
│   └── TestCase_TC04.xlsx
├── results/
│   ├── results_ortools.json
│   ├── results_alns.json
│   └── results_greedy.json
├── solve_ortools.py
├── solve_alns.py
├── solve_greedy.py
├── compare_solvers.py
├── web/
│   ├── backend/
│   │   └── server.js
│   └── frontend/
│       ├── src/
│       └── package.json
└── README.md
```
