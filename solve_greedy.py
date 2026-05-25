from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path
from typing import Any

from solve_alns import ALNSState, best_insertion, build_route_summary, sharing_limit
from solve_ortools import parse_workbook


def vehicle_preference_rank(preference: str) -> int:
    preference = preference.strip().lower()
    if preference == "premium":
        return 0
    if preference == "normal":
        return 1
    return 2


def employee_sort_key(employee: Any, data: Any) -> tuple[int, int, int, int, int, str]:
    nearest_vehicle_distance = min(
        (
            (vehicle.current_lat - employee.pickup_lat) ** 2 + (vehicle.current_lng - employee.pickup_lng) ** 2
            for vehicle in data.vehicles
        ),
        default=0.0,
    )
    return (
        sharing_limit(employee),
        vehicle_preference_rank(employee.vehicle_preference),
        int(employee.latest_drop),
        int(employee.priority),
        int(round(nearest_vehicle_distance * 1_000_000)),
        employee.employee_id,
    )


def build_initial_state(data: Any) -> tuple[ALNSState, list[str]]:
    state = ALNSState(routes=[[] for _ in data.vehicles], unassigned=[], data=data)
    ordered_employees = sorted(data.employees, key=lambda employee: employee_sort_key(employee, data))
    ordered_ids = [employee.employee_id for employee in ordered_employees]

    for employee in ordered_employees:
        vehicle_idx, position, _ = best_insertion(state, employee.employee_id)
        if vehicle_idx is None or position is None:
            state.unassigned.append(employee.employee_id)
            continue
        state.routes[vehicle_idx].insert(position, employee.employee_id)

    return state, ordered_ids


def greedy_route_fill(state: ALNSState, ordered_ids: list[str]) -> ALNSState:
    """
    One-pass greedy insertion that keeps inserting the next most urgent employee
    into the route-position pair with the best objective value.
    """
    repaired = ALNSState(routes=[[] for _ in state.data.vehicles], unassigned=[], data=state.data)

    for employee_id in ordered_ids:
        vehicle_idx, position, _ = best_insertion(repaired, employee_id)
        if vehicle_idx is None or position is None:
            repaired.unassigned.append(employee_id)
            continue
        repaired.routes[vehicle_idx].insert(position, employee_id)

    return repaired


def solve_case(path: Path) -> dict[str, Any]:
    data = parse_workbook(path)
    data.office_lat = data.employees[0].drop_lat
    data.office_lng = data.employees[0].drop_lng
    data.employees_by_id = {employee.employee_id: employee for employee in data.employees}

    initial, ordered_ids = build_initial_state(data)
    filled = greedy_route_fill(initial, ordered_ids)

    return build_route_summary(filled)


def summarize_result(result: dict[str, Any]) -> str:
    header = result["status"]
    if result["dropped_employees"]:
        header = f"{header} ({', '.join(result['dropped_employees'])} dropped)"

    lines = [
        header,
        f"  optimized cost: {result['optimized_cost']} vs baseline {result['total_baseline_cost']} (savings {result['cost_savings']} / {result['cost_savings_pct']}%)",
        f"  optimized employee time: {result['optimized_employee_time_min']} vs baseline {result['total_baseline_time_min']} (savings {result['time_savings']} / {result['time_savings_pct']}%)",
    ]
    if result["dropped_employees"]:
        lines.append(f"  dropped employees: {', '.join(result['dropped_employees'])}")
    for route in result["routes"]:
        stop_text = " -> ".join(f"{stop['node']}[{stop['time_min']}m]" for stop in route["stops"])
        lines.append(f"  {route['vehicle_id']}: {stop_text}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Solve corporate mobility testcases with a greedy heuristic")
    parser.add_argument("--input", type=Path, default=Path("TestCases"), help="Folder containing testcase .xlsx files")
    parser.add_argument("--output", type=Path, default=Path("results_greedy.json"), help="Path to write structured JSON results")
    args = parser.parse_args()

    input_path = args.input
    if input_path.is_file():
        workbook_paths = [input_path]
    else:
        workbook_paths = sorted(input_path.glob("*.xlsx"))

    results: list[dict[str, Any]] = []
    for workbook_path in workbook_paths:
        result = solve_case(workbook_path)
        results.append(result)
        print(summarize_result(result))
        print()

    args.output.write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()