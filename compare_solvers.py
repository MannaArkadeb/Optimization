from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from solve_ortools import parse_workbook


def load_solver_results(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"Missing results file: {path}")
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, list):
        raise ValueError(f"Expected a list in {path}")
    return data


def testcase_order(testcases_dir: Path) -> list[Path]:
    paths = sorted(testcases_dir.glob("*.xlsx"))
    if not paths:
        raise FileNotFoundError(f"No testcase files found in {testcases_dir}")
    return paths


def build_case_metadata(testcase_paths: list[Path]) -> dict[str, dict[str, Any]]:
    metadata: dict[str, dict[str, Any]] = {}
    for testcase_path in testcase_paths:
        data = parse_workbook(testcase_path)
        metadata[testcase_path.name] = {
            "employees": [employee.employee_id for employee in data.employees],
            "latest_drop": {employee.employee_id: employee.latest_drop for employee in data.employees},
        }
    return metadata


def align_entries(entries: list[dict[str, Any]], case_paths: list[Path]) -> dict[str, dict[str, Any]]:
    aligned: dict[str, dict[str, Any]] = {}
    for index, entry in enumerate(entries):
        case_name = entry.get("test_case")
        if not case_name:
            if index >= len(case_paths):
                continue
            case_name = case_paths[index].name
        aligned[str(case_name)] = entry
    return aligned


def delivery_times_from_routes(routes: list[dict[str, Any]]) -> dict[str, int]:
    delivery: dict[str, int] = {}
    for route in routes:
        stops = route.get("stops", [])
        office_time = None
        picked: list[str] = []
        for stop in stops:
            node = str(stop.get("node", ""))
            stop_time = int(round(float(stop.get("time_min", 0))))
            if node.startswith("D_"):
                employee_id = node[2:]
                delivery[employee_id] = stop_time
            elif node.startswith("P_"):
                picked.append(node[2:])
            elif node == "OFFICE_END":
                office_time = stop_time

        if office_time is not None:
            for employee_id in picked:
                delivery.setdefault(employee_id, office_time)

    return delivery


def evaluate_solver_entry(entry: dict[str, Any], case_meta: dict[str, Any]) -> dict[str, Any]:
    all_employees: list[str] = case_meta["employees"]
    latest_drop: dict[str, int] = case_meta["latest_drop"]

    dropped = set(str(employee_id) for employee_id in entry.get("dropped_employees", []))
    assigned_employees = [employee_id for employee_id in all_employees if employee_id not in dropped]
    assigned_count = len(assigned_employees)

    routes = entry.get("routes", [])
    delivery = delivery_times_from_routes(routes)
    on_time = 0
    for employee_id in assigned_employees:
        delivered_at = delivery.get(employee_id)
        if delivered_at is None:
            continue
        if delivered_at <= latest_drop[employee_id]:
            on_time += 1

    optimized_cost = float(entry.get("optimized_cost", 0.0))
    optimized_employee_time = float(entry.get("optimized_employee_time_min", entry.get("optimized_time_min", 0.0)))

    return {
        "assigned_pickups": assigned_count,
        "on_time_dropoffs": on_time,
        "optimized_cost": optimized_cost,
        "optimized_employee_time_min": optimized_employee_time,
    }


def rank_tuple(metrics: dict[str, Any]) -> tuple[int, int, float, float]:
    return (
        int(metrics["assigned_pickups"]),
        int(metrics["on_time_dropoffs"]),
        -float(metrics["optimized_cost"]),
        -float(metrics["optimized_employee_time_min"]),
    )


def compare_solvers(results_dir: Path, testcases_dir: Path) -> dict[str, Any]:
    case_paths = testcase_order(testcases_dir)
    case_meta = build_case_metadata(case_paths)

    solver_files = {
        "ortools": results_dir / "results_ortools.json",
        "alns": results_dir / "results_alns.json",
        "greedy": results_dir / "results_greedy.json",
    }

    aligned_results = {
        solver: align_entries(load_solver_results(path), case_paths)
        for solver, path in solver_files.items()
    }

    case_reports: list[dict[str, Any]] = []
    win_count = {"ortools": 0, "alns": 0, "greedy": 0}

    for case_path in case_paths:
        case_name = case_path.name
        per_solver: dict[str, Any] = {}

        for solver in ("ortools", "alns", "greedy"):
            entry = aligned_results[solver].get(case_name)
            if entry is None:
                continue
            metrics = evaluate_solver_entry(entry, case_meta[case_name])
            per_solver[solver] = {
                **metrics,
                "rank_key": list(rank_tuple(metrics)),
            }

        if not per_solver:
            continue

        best_solver = max(per_solver.items(), key=lambda item: rank_tuple(item[1]))[0]
        win_count[best_solver] += 1
        case_reports.append(
            {
                "test_case": case_name,
                "total_employees": len(case_meta[case_name]["employees"]),
                "best_solver": best_solver,
                "best_metrics": {
                    "assigned_pickups": per_solver[best_solver]["assigned_pickups"],
                    "on_time_dropoffs": per_solver[best_solver]["on_time_dropoffs"],
                    "optimized_cost": per_solver[best_solver]["optimized_cost"],
                    "optimized_employee_time_min": per_solver[best_solver]["optimized_employee_time_min"],
                },
                "criteria_order": [
                    "max assigned_pickups",
                    "max on_time_dropoffs",
                    "min optimized_cost",
                    "min optimized_employee_time_min",
                ],
                "solver_metrics": per_solver,
            }
        )

    overall_best_solver = max(win_count.items(), key=lambda item: item[1])[0]

    return {
        "overall_best_solver": overall_best_solver,
        "wins_by_solver": win_count,
        "cases": case_reports,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare OR-Tools, ALNS, and greedy solver outputs")
    parser.add_argument("--results-dir", type=Path, default=Path("results"), help="Directory containing results_*.json files")
    parser.add_argument("--testcases-dir", type=Path, default=Path("TestCases"), help="Directory containing testcase .xlsx files")
    parser.add_argument("--output", type=Path, default=Path("results") / "comparison_summary.json", help="Comparison output JSON path")
    args = parser.parse_args()

    report = compare_solvers(args.results_dir, args.testcases_dir)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"Overall best solver: {report['overall_best_solver']}")
    print("Wins by solver:")
    for solver, wins in report["wins_by_solver"].items():
        print(f"  {solver}: {wins}")

    print("Per testcase winner:")
    for case_report in report["cases"]:
        print(f"  {case_report['test_case']}: {case_report['best_solver']}")


if __name__ == "__main__":
    main()